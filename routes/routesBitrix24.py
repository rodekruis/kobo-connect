from fastapi import APIRouter, Request, HTTPException, Header, Depends
from fastapi.responses import JSONResponse
from utils.cosmos import add_submission, update_submission_status
from utils.utilsKobo import (
    KoboAttachmentError,
    clean_kobo_data,
    get_attachment_dict,
    get_kobo_attachment,
)
from utils.logger import logger
from clients.bitrix24_api_client import Bitrix24
import os
import re
import base64
import requests
router = APIRouter()


def required_headers_bitrix24(targeturl: str = Header()):
    return targeturl


@router.post("/kobo-to-bitrix24", tags=["Bitrix24"])
async def kobo_to_bitrix24(
    request: Request, dependencies=Depends(required_headers_bitrix24)
):
    """Send a Kobo submission to Bitrix24."""

    kobo_data = await request.json()
    kobo_data["formhub/uuid"] = kobo_data.get("_uuid", "")
    extra_logs = {"environment": os.getenv("ENV")}
    try:
        extra_logs["kobo_form_id"] = str(kobo_data["_xform_id_string"])
        extra_logs["kobo_form_version"] = str(kobo_data["__version__"])
        extra_logs["kobo_submission_id"] = str(kobo_data["_id"])
    except KeyError:
        raise HTTPException(status_code=422, detail="Not a valid Kobo submission")
    kobo_data = clean_kobo_data(kobo_data)

    target_response = {}

    # store the kobo submission uuid and status in cosmos, to avoid duplicate submissions
    if "formhub/uuid" not in kobo_data:
        kobo_data["formhub/uuid"] = kobo_data["_uuid"]

    submission = add_submission(kobo_data)
    if submission["status"] == "success":
        return JSONResponse(
            status_code=200,
            content={"detail": "Submission has already been successfully processed"},
        )

    # initialize Bitrix24 API client
    client = Bitrix24(request.headers["targeturl"], request.headers["targetkey"], request.headers.get("userid", "1"))

    # --- Begin SPA logic ---
    payload = {"fields": {}}

    # Read entityTypeId from header (required for SPA)
    if "entitytypeid" not in request.headers:
        error_message = "Missing entityTypeId in headers for SPA"
        logger.error(f"Failed: {error_message}", extra=extra_logs)
        update_submission_status(submission, "failed", error_message)
        raise HTTPException(status_code=422, detail=error_message)
    
    payload["entityTypeId"] = int(request.headers["entitytypeid"])
    
    operation = kobo_data.get("operation", "add").lower()
    
    if operation == "update":
        record_id = kobo_data.get("id")
        if not record_id:
            error_message = "Field 'id' not found in Kobo submission data"
            logger.error(f"Failed: {error_message}", extra=extra_logs)
            update_submission_status(submission, "failed", error_message)
            raise HTTPException(status_code=422, detail=error_message)
        payload["id"] = int(record_id)
        target_entity = "crm.item.update"
    else:
        target_entity = "crm.item.add.json"

    # Loop through headers to map Kobo data to Bitrix24 fields
    for kobo_field, target_field in request.headers.items():
        if kobo_field.lower() in ["targeturl", "targetkey", "entitytypeid", "id", "operation","kobotoken"]:
            continue

        multi = False
        repeat, repeat_no, repeat_question = False, 0, ""
        attachment = False

        if "multi:" in kobo_field:
            kobo_field = kobo_field.split(":")[1]
            multi = True
        if "repeat:" in kobo_field:
            split = kobo_field.split(":")
            kobo_field = split[1]
            repeat_no = int(split[2])
            repeat_question = split[3]
            repeat = True
        if "attachment-" in kobo_field:
            kobo_field = kobo_field.split("-")[1]
            attachment = True
        
        if kobo_field not in kobo_data.keys():  # <-- now runs AFTER prefix is stripped
            continue

        if multi:
            kobo_value = kobo_data[kobo_field].split(" ")
        elif repeat:
            if 0 <= repeat_no < len(kobo_data[kobo_field]):
                kobo_data[kobo_field][repeat_no] = clean_kobo_data(
                    kobo_data[kobo_field][repeat_no]
                )
                if repeat_question not in kobo_data[kobo_field][repeat_no].keys():
                    continue
                kobo_value = kobo_data[kobo_field][repeat_no][repeat_question]
            else:
                continue
        elif attachment:
            try:
                print(f"RAW FIELD VALUE: {kobo_data[kobo_field]}", flush=True)
                filename = kobo_data[kobo_field].split("/")[-1]
                print(f"FILENAME: {filename}", flush=True)
                attachment_dict = get_attachment_dict(kobo_data)
                print(f"ATTACHMENT DICT KEYS: {list(attachment_dict.keys())}", flush=True)
                # Kobo stores files under a cleaned-up name (e.g. spaces become
                # underscores), but the answer keeps the original name. Kobo
                # records that original name in "media_file_basename", so use it
                # to find the stored name.
                for att in kobo_data.get("_attachments") or []:
                    if att.get("media_file_basename") == filename:
                        filename = att["filename"].split("/")[-1]
                        break
                if filename not in attachment_dict:
                    print(f"ATTACHMENT NOT FOUND: {filename}", flush=True)
                    continue
                response = requests.get(
                    attachment_dict[filename]["url"],
                    headers={"Authorization": f"Token {request.headers.get('kobotoken')}"}
                )
                print(f"DOWNLOAD STATUS: {response.status_code}", flush=True)
                file_bytes = response.content
                print(f"BYTES: {len(file_bytes)}", flush=True)
                kobo_value = [filename, base64.b64encode(file_bytes).decode("utf-8")]
            except KoboAttachmentError as error:
                error_message = str(error)
                logger.error("Failed: %s", error_message, extra=extra_logs)
                update_submission_status(submission, "failed", error_message)
                raise HTTPException(status_code=502, detail=error_message) from error
            except Exception as e:
                print(f"ATTACHMENT ERROR: {e}", flush=True)
                continue
        else:
            kobo_value = kobo_data[kobo_field]

        payload["fields"][target_field] = kobo_value

    if len(payload["fields"]) == 0:
        error_message = "No fields found in submission or no mappings found in headers"
        logger.error(f"Failed: {error_message}", extra=extra_logs)
        update_submission_status(submission, "failed", error_message)

    import json

    # Send to Bitrix24
    response = client.request(
        "POST",
        target_entity,
        payload,
        logs=extra_logs,
    )

    if "result" not in response.keys():
        error_message = response.content.decode("utf-8")
        logger.error(f"Failed: {error_message}", extra=extra_logs)
        update_submission_status(submission, "failed", error_message)
    else:
        target_response[target_entity] = response

    logger.info("Success", extra=extra_logs)
    update_submission_status(submission, "success")
    return JSONResponse(status_code=200, content=target_response)
