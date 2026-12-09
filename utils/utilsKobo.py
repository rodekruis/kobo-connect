import requests
import time
from fastapi import Header
from utils.logger import logger

ATTACHMENT_TIMEOUT = 20
ATTACHMENT_POLL_INTERVAL = 1
ATTACHMENT_REQUEST_TIMEOUT = (2, 3)


class KoboAttachmentError(RuntimeError):
    """Raised when a Kobo attachment cannot be retrieved."""


def required_headers_kobo(kobotoken: str = Header(), koboasset: str = Header()):
    return kobotoken, koboasset


def required_headers_121_kobo(
    url121: str = Header(),
    username121: str = Header(),
    password121: str = Header(),
    kobotoken: str = Header(),
    koboasset: str = Header(),
):
    return url121, username121, password121, kobotoken, koboasset


def get_kobo_attachment(url: str, kobo_token: str) -> bytes:
    """Get attachment from kobo"""
    headers = {"Authorization": f"Token {kobo_token}"}
    deadline = time.monotonic() + ATTACHMENT_TIMEOUT

    while time.monotonic() < deadline:
        try:
            data_request = requests.get(
                url, headers=headers, timeout=ATTACHMENT_REQUEST_TIMEOUT
            )
        except requests.exceptions.RequestException as error:
            logger.error(f"Kobo attachment request failed for {url}: {error}")
        else:
            if data_request.status_code == 200:
                data = data_request.content
                if data:
                    return data
                logger.warning(f"Kobo attachment is not ready for {url}")
            else:
                logger.error(
                    f"Kobo attachment fetch failed: "
                    f"{data_request.status_code} for {url}"
                )

        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(ATTACHMENT_POLL_INTERVAL, remaining))

    raise KoboAttachmentError(
        f"Kobo attachment could not be retrieved before deadline: {url}"
    )


def _attachment_dict(attachments_list):
    attachments = {}
    for attachment in attachments_list:
        try:
            filename = attachment["filename"].split("/")[-1]
            attachments[filename] = {
                "url": attachment["download_url"],
                "mimetype": attachment["mimetype"],
            }
        except (AttributeError, KeyError, TypeError) as error:
            logger.warning(
                f"Missing expected attachment data: {error}. "
                "Skipping attachment."
            )
    return attachments


def get_attachment_dict(kobo_data, kobotoken=None, koboasset=None):
    """Create a dictionary that maps the attachment filenames to their URL."""
    attachments_list = kobo_data.get("_attachments")
    if attachments_list is None:
        return {}
    if not isinstance(attachments_list, list):
        raise KoboAttachmentError(
            "Kobo submission has invalid attachment metadata"
        )
    if not attachments_list:
        return {}

    attachments = _attachment_dict(attachments_list)
    if len(attachments) >= len(attachments_list):
        logger.info(f"Using {len(attachments)} attachments from kobo_data")
        return attachments

    if kobotoken and koboasset and "_id" in kobo_data:
        headers = {"Authorization": f"Token {kobotoken}"}
        url = (
            f"https://kobo.ifrc.org/api/v2/assets/{koboasset}/data/"
            f"{kobo_data['_id']}/?format=json"
        )
        deadline = time.monotonic() + ATTACHMENT_TIMEOUT

        while True:
            try:
                data_request = requests.get(
                    url, headers=headers, timeout=ATTACHMENT_REQUEST_TIMEOUT
                )
                data_request.raise_for_status()
                data = data_request.json()
                if isinstance(data, dict):
                    api_attachments = data.get("_attachments", [])
                else:
                    api_attachments = []
                if isinstance(api_attachments, list):
                    available = _attachment_dict(api_attachments)
                    if len(available) >= len(attachments_list):
                        logger.info(
                            f"Retrieved {len(available)} attachments from API "
                            f"for submission {kobo_data['_id']}"
                        )
                        return available
            except requests.exceptions.RequestException as error:
                logger.error(
                    f"Failed to fetch attachment data from Kobo API for "
                    f"submission {kobo_data['_id']}: {error}"
                )
            except ValueError as error:
                logger.error(
                    f"Failed to parse JSON response from Kobo API: {error}"
                )

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(ATTACHMENT_POLL_INTERVAL, remaining))

    raise KoboAttachmentError("Kobo attachment metadata is not available")


def clean_kobo_data(kobo_data):
    """Clean Kobo data by removing group names and converting keys to lowercase."""
    kobo_data_clean = {k.lower(): v for k, v in kobo_data.items()}
    # remove group names
    for key in list(kobo_data_clean.keys()):
        new_key = key.split("/")[-1]
        kobo_data_clean[new_key] = kobo_data_clean.pop(key)
    return kobo_data_clean


def required_headers_linked_kobo(
    kobotoken: str = Header(),
    childasset: str = Header(),
    childlist: str = Header(),
    parentasset: str = Header(),
    parentquestion: str = Header(),
):
    return kobotoken, childasset, childlist, parentasset, parentquestion
