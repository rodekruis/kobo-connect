import os
import sys
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from main import app
from routes import routes121, routesBitrix24


@pytest.mark.parametrize(
    "endpoint",
    ["/kobo-to-121", "/kobo-update-121", "/kobo-to-generic", "/kobo-to-bitrix24"],
)
def test_incomplete_attachment_metadata_stops_forwarding(endpoint, monkeypatch):
    submission = {
        "_id": 1,
        "_uuid": "submission-1",
        "_xform_id_string": "form-1",
        "__version__": "v1",
        "_attachments": [{"filename": "photo.jpg"}],
        "photo": "photo.jpg",
        "referenceid": "registration-1",
    }
    headers = {
        "url121": "https://121.test",
        "username121": "test",
        "password121": "test",
        "programid": "1",
        "targeturl": "https://target.test",
        "targetkey": "test",
        "entitytypeid": "1",
        "photo": "photo",
        "attachment-photo": "file",
    }
    login = Mock()
    post = Mock()
    patch = Mock()
    bitrix_client = Mock()
    status_update = Mock()
    stored_submission = {"id": "submission-1", "status": "pending"}
    monkeypatch.setattr(routes121, "login121", login)
    monkeypatch.setattr(routes121.requests, "post", post)
    monkeypatch.setattr(routes121.requests, "patch", patch)
    monkeypatch.setattr(routesBitrix24, "Bitrix24", Mock(return_value=bitrix_client))
    monkeypatch.setattr(
        routesBitrix24, "add_submission", Mock(return_value=stored_submission)
    )
    monkeypatch.setattr(routesBitrix24, "update_submission_status", status_update)

    with TestClient(app) as client:
        response = client.post(endpoint, headers=headers, json=submission)

    detail = "Kobo attachment metadata is not available"
    assert response.status_code == 502
    assert response.json() == {"detail": detail}
    login.assert_not_called()
    post.assert_not_called()
    patch.assert_not_called()
    bitrix_client.request.assert_not_called()
    if endpoint == "/kobo-to-bitrix24":
        status_update.assert_called_once_with(stored_submission, "failed", detail)
