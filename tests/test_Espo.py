"""Tests for /kobo-to-espocrm with EspoCRM, Cosmos DB and Kobo replaced by in-memory fakes.

Each test sends a fixed Kobo submission + header mapping and asserts the exact
requests the route makes to EspoCRM.
"""

import base64
import os
import sys
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from clients.espo_api_client import http_build_query
from main import app
from routes import routesEspo
from utils import utilsKobo

client = TestClient(app)

ESPO_HEADERS = {"targeturl": "https://espo.test", "targetkey": "espo-key"}


class FakeEspo:
    """Records every EspoAPI.request call and returns canned responses.

    Unconfigured POST/PUT calls succeed with a generated id; unconfigured GET
    calls fail with 404, like a non-existent entity in EspoCRM.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []
        self.responses: dict[tuple[str, str], Any] = {}

    def request(self, method: str, action: str, params: dict[str, Any] | None = None):
        self.calls.append((method, action, params))
        response = self.responses.get((method, action))
        if isinstance(response, Exception):
            raise response
        if response is not None:
            return response
        if method == "POST":
            return {"id": f"{action.lower()}-new"}
        if method == "PUT":
            return {"id": action.split("/")[-1]}
        raise HTTPException(status_code=404, detail="Not Found")


@pytest.fixture
def espo(monkeypatch) -> FakeEspo:
    fake = FakeEspo()
    monkeypatch.setattr(routesEspo, "EspoAPI", lambda url, key: fake)
    return fake


@pytest.fixture
def cosmos(monkeypatch) -> list[tuple[str, str | None]]:
    """Fake Cosmos DB; returns the list of submission status updates."""
    status_updates: list[tuple[str, str | None]] = []
    monkeypatch.setattr(
        routesEspo,
        "add_submission",
        lambda data: {"id": data["_uuid"], "status": "pending"},
    )
    monkeypatch.setattr(
        routesEspo,
        "update_submission_status",
        lambda submission, status, error_message=None: status_updates.append(
            (status, error_message)
        ),
    )
    return status_updates


def make_submission(**fields: Any) -> dict[str, Any]:
    submission = {
        "_id": 8687623,
        "_uuid": "17be4d17-e0ba-4c35-9ced-17b97bdf8707",
        "formhub/uuid": "3a56fb6d07a3439bb77a98fade5ac71c",
        "__version__": "vFZCyt7cwkxG2AaGVb5EzG",
        "_xform_id_string": "aeiaPbvwnbj4KZJUj899kr",
        "_attachments": [],
    }
    submission.update(fields)
    return submission


def post(submission: dict[str, Any], mapping: dict[str, str]):
    return client.post(
        "/kobo-to-espocrm", headers={**ESPO_HEADERS, **mapping}, json=submission
    )


def test_creates_records_with_plain_multi_select_and_datetime_fields(espo, cosmos):
    submission = make_submission(
        **{
            "group_info/Full_Name": "Ana Silva",
            "services": "food cash shelter",
            "start": "2025-06-17T16:32:06.113+02:00",
            "due_date": "2025-06-18",
            "task_name": "Follow up",
            "unmapped": "ignored",
        }
    )
    mapping = {
        "full_name": "Contact.name",
        "multi.services": "Contact.services",
        "start": "Contact.startText",
        "task_name": "CTask.name",
        "due_date": "CTask.dueDate",
    }

    response = post(submission, mapping)

    assert response.status_code == 200
    assert espo.calls == [
        (
            "POST",
            "Contact",
            {
                "name": "Ana Silva",
                "services": ["food", "cash", "shelter"],
                "startText": "2025-06-17T16:32:06.113+02:00",
            },
        ),
        ("POST", "CTask", {"name": "Follow up", "dueDate": "2025-06-18"}),
    ]
    assert response.json() == {
        "Contact": {"id": "contact-new"},
        "CTask": {"id": "ctask-new"},
    }
    assert cosmos == [("success", None)]


def test_maps_repeat_group_items_by_index(espo, cosmos):
    submission = make_submission(
        household=[
            {"household/member_name": "Ana", "household/member_age": "34"},
            {"household/member_name": "Ben"},
        ]
    )
    mapping = {
        "repeat.household.0.member_name": "Contact.member1Name",
        "repeat.household.0.member_age": "Contact.member1Age",
        "repeat.household.1.member_name": "Contact.member2Name",
        # Missing question and out-of-range index are silently skipped
        "repeat.household.1.member_age": "Contact.member2Age",
        "repeat.household.2.member_name": "Contact.member3Name",
    }

    response = post(submission, mapping)

    assert response.status_code == 200
    assert espo.calls == [
        (
            "POST",
            "Contact",
            {"member1Name": "Ana", "member1Age": "34", "member2Name": "Ben"},
        )
    ]


def test_updates_existing_record_matched_by_updaterecordby(espo, cosmos):
    espo.responses[("GET", "Contact")] = {"list": [{"id": "contact-42"}]}
    submission = make_submission(updaterecordby="+31612345678", status="visited")
    mapping = {"updaterecordby": "Contact.phoneNumber", "status": "Contact.status"}

    response = post(submission, mapping)

    assert response.status_code == 200
    assert espo.calls == [
        (
            "GET",
            "Contact",
            {
                "where": [
                    {
                        "type": "equals",
                        "attribute": "phoneNumber",
                        "value": "+31612345678",
                    }
                ]
            },
        ),
        ("PUT", "Contact/contact-42", {"status": "visited"}),
    ]
    assert response.json() == {"Contact": {"id": "contact-42"}}
    assert cosmos == [("success", None)]


@pytest.mark.parametrize("matches", [[], [{"id": "a"}, {"id": "b"}]])
def test_update_fails_when_record_to_update_is_not_unique(espo, cosmos, matches):
    espo.responses[("GET", "Contact")] = {"list": matches}
    submission = make_submission(updaterecordby="+31612345678", status="visited")
    mapping = {"updaterecordby": "Contact.phoneNumber", "status": "Contact.status"}

    response = post(submission, mapping)

    assert response.status_code == 400
    assert f"Found {len(matches)} records of entity Contact" in response.json()["detail"]
    assert [call[0] for call in espo.calls] == ["GET"]
    assert cosmos[0][0] == "failed"


def test_skipconnect_skips_submission_and_marks_it_skipped(espo, cosmos):
    submission = make_submission(skipconnect="1", status="visited")

    response = post(submission, {"status": "Contact.status"})

    assert response.status_code == 200
    assert response.json() == {"message": "Skipping submission"}
    assert espo.calls == []
    assert cosmos == [("skipped", None)]


def test_already_processed_submission_is_not_sent_again(espo, cosmos, monkeypatch):
    monkeypatch.setattr(
        routesEspo, "add_submission", lambda data: {"id": "x", "status": "success"}
    )

    response = post(make_submission(status="visited"), {"status": "Contact.status"})

    assert response.status_code == 200
    assert espo.calls == []


def test_links_related_records(espo, cosmos):
    espo.responses[("GET", "District")] = {"list": [{"id": "district-7"}]}
    espo.responses[("GET", "Account")] = {"list": [{"id": "account-3"}]}
    submission = make_submission(district="Kampala", org="NLRC")
    mapping = {
        # Related entity inferred from link name: district -> District
        "district": "Contact.district.name",
        # Related entity given explicitly: Account via link 'organisation'
        "org": "Contact.Account.organisation.name",
    }

    response = post(submission, mapping)

    assert response.status_code == 200
    assert espo.calls == [
        (
            "GET",
            "District",
            {"where": [{"type": "equals", "attribute": "name", "value": "Kampala"}]},
        ),
        (
            "GET",
            "Account",
            {"where": [{"type": "equals", "attribute": "name", "value": "NLRC"}]},
        ),
        (
            "POST",
            "Contact",
            {"districtId": "district-7", "organisationId": "account-3"},
        ),
    ]


def test_related_lookup_fails_when_match_is_not_unique(espo, cosmos):
    espo.responses[("GET", "District")] = {"list": [{"id": "a"}, {"id": "b"}]}
    submission = make_submission(district="Kampala")

    response = post(submission, {"district": "Contact.district.name"})

    assert response.status_code == 400
    assert "Found 2 records of entity District" in response.json()["detail"]
    assert [call[0] for call in espo.calls] == ["GET"]
    assert cosmos[0][0] == "failed"


@pytest.mark.parametrize("status_code", [401, 404, 500])
def test_related_lookup_error_marks_submission_failed(espo, cosmos, status_code):
    espo.responses[("GET", "District")] = HTTPException(
        status_code=status_code, detail="error"
    )
    submission = make_submission(district="Kampala", status="visited")
    mapping = {"district": "Contact.district.name", "status": "Contact.status"}

    response = post(submission, mapping)

    error = "Failed to look up related entity 'District' in EspoCRM"
    assert response.status_code == 400
    assert response.json() == {"detail": error}
    assert [call[0] for call in espo.calls] == ["GET"]
    assert cosmos == [("failed", error)]


def test_uploads_attachment_and_links_it_to_record(espo, cosmos, monkeypatch):
    file_content = b"\xff\xd8 fake jpeg bytes"
    fetched: list[tuple[str, str]] = []

    def fake_get_kobo_attachment(url: str, token: str) -> bytes:
        fetched.append((url, token))
        return file_content

    monkeypatch.setattr(routesEspo, "get_kobo_attachment", fake_get_kobo_attachment)
    espo.responses[("POST", "Attachment")] = {"id": "attachment-1"}
    submission = make_submission(
        photo="photo 1.jpg",
        _attachments=[
            {
                "filename": "user/attachments/abc/photo_1.jpg",
                "download_url": "https://kobo.test/photo_1.jpg",
                "mimetype": "image/jpeg",
            }
        ],
    )

    response = post(submission, {"photo": "Contact.photo", "kobotoken": "kobo-token"})

    assert response.status_code == 200
    assert fetched == [("https://kobo.test/photo_1.jpg", "kobo-token")]
    b64 = base64.b64encode(file_content).decode()
    assert espo.calls == [
        (
            "POST",
            "Attachment",
            {
                "name": "photo 1.jpg",
                "type": "image/jpeg",
                "role": "Attachment",
                "relatedType": "Contact",
                "field": "photo",
                "file": f"data:image/jpeg;base64,{b64}",
            },
        ),
        ("POST", "Contact", {"photoId": "attachment-1"}),
    ]


def test_attachment_requires_kobotoken(espo, cosmos):
    submission = make_submission(
        photo="photo.jpg",
        _attachments=[
            {
                "filename": "photo.jpg",
                "download_url": "https://kobo.test/photo.jpg",
                "mimetype": "image/jpeg",
            }
        ],
    )

    response = post(submission, {"photo": "Contact.photo"})

    assert response.status_code == 400
    assert "'kobotoken' needs to be specified" in response.json()["detail"]
    assert espo.calls == []


def test_submission_without_attachments_does_not_call_kobo_api(monkeypatch):
    def unexpected_request(*args, **kwargs):
        pytest.fail("Unexpected Kobo request without attachments")

    monkeypatch.setattr(utilsKobo.requests, "get", unexpected_request)

    assert utilsKobo.get_attachment_dict(
        {"_id": 123, "_attachments": []}, "kobo-token", "asset-id"
    ) == {}


def test_incomplete_attachment_metadata_is_polled_until_available(monkeypatch):
    metadata = {
        "filename": "photo.jpg",
        "download_url": "https://kobo.test/photo.jpg",
        "mimetype": "image/jpeg",
    }
    responses = iter(
        [
            {"_attachments": []},
            {"_attachments": [metadata]},
        ]
    )
    requests_made: list[str] = []

    class FakeResponse:
        def __init__(self, data):
            self.data = data

        def raise_for_status(self):
            pass

        def json(self):
            return self.data

    def fake_request(url, **kwargs):
        requests_made.append(url)
        return FakeResponse(next(responses))

    monkeypatch.setattr(utilsKobo.requests, "get", fake_request)
    monkeypatch.setattr(utilsKobo.time, "sleep", lambda _: None)

    attachments = utilsKobo.get_attachment_dict(
        {"_id": 123, "_attachments": [{"filename": "photo.jpg"}]},
        "kobo-token",
        "asset-id",
    )

    assert attachments == {
        "photo.jpg": {
            "url": "https://kobo.test/photo.jpg",
            "mimetype": "image/jpeg",
        }
    }
    assert len(requests_made) == 2


def test_missing_attachment_metadata_raises_after_deadline(monkeypatch):
    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {"_attachments": []}

    monkeypatch.setattr(utilsKobo, "ATTACHMENT_TIMEOUT", 0)
    monkeypatch.setattr(
        utilsKobo.requests, "get", lambda *args, **kwargs: FakeResponse()
    )

    with pytest.raises(
        utilsKobo.KoboAttachmentError,
        match="Kobo attachment metadata is not available",
    ):
        utilsKobo.get_attachment_dict(
            {"_id": 123, "_attachments": [{"filename": "photo.jpg"}]},
            "kobo-token",
            "asset-id",
        )


def test_small_kobo_attachment_is_returned(monkeypatch):
    class FakeResponse:
        status_code = 200
        content = b"small"

    monkeypatch.setattr(
        utilsKobo.requests, "get", lambda *args, **kwargs: FakeResponse()
    )

    assert utilsKobo.get_kobo_attachment(
        "https://kobo.test/photo.jpg", "kobo-token"
    ) == b"small"


def test_unavailable_attachment_metadata_marks_submission_failed(
    espo, cosmos, monkeypatch
):
    def unavailable_metadata(*args, **kwargs):
        raise utilsKobo.KoboAttachmentError(
            "Kobo attachment metadata is not available"
        )

    monkeypatch.setattr(
        routesEspo, "get_attachment_dict", unavailable_metadata
    )
    submission = make_submission(
        photo="photo.jpg",
        _attachments=[{"filename": "photo.jpg"}],
    )

    response = post(
        submission,
        {
            "photo": "Contact.photo",
            "kobotoken": "kobo-token",
            "koboasset": "asset-id",
        },
    )

    assert response.status_code == 400
    assert response.json() == {
        "detail": "Kobo attachment metadata is not available"
    }
    assert cosmos == [
        ("failed", "Kobo attachment metadata is not available")
    ]


def test_espo_error_marks_submission_failed(espo, cosmos):
    espo.responses[("POST", "Contact")] = HTTPException(status_code=500, detail="boom")

    response = post(make_submission(status="visited"), {"status": "Contact.status"})

    assert response.status_code == 400
    assert response.json() == {"detail": "Failed to create record in entity 'Contact'"}
    assert cosmos == [("failed", "Failed to create record in entity 'Contact'")]


def test_http_build_query_encodes_nested_where_clause():
    query = http_build_query(
        {"where": [{"type": "equals", "attribute": "name", "value": "Kampala"}]}
    )

    assert query == (
        "where%5B0%5D%5Btype%5D=equals"
        "&where%5B0%5D%5Battribute%5D=name"
        "&where%5B0%5D%5Bvalue%5D=Kampala"
    )
