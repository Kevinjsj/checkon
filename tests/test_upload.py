"""3. 업로드 크기·형식 거부 테스트."""

import pytest
from fastapi.testclient import TestClient

from paper_company.ingest.extract import UploadRejected, validate_upload


def test_validate_upload_size_limit():
    large_data = b"a" * (10 * 1024 * 1024 + 1)
    with pytest.raises(UploadRejected) as exc:
        validate_upload("terms.txt", "text/plain", large_data, max_bytes=10 * 1024 * 1024, max_pages=200)
    assert exc.value.status == 413
    assert exc.value.code == "file_too_large"


def test_validate_upload_unsupported_extension():
    with pytest.raises(UploadRejected) as exc:
        validate_upload("terms.exe", "application/octet-stream", b"MZtest", max_bytes=10 * 1024 * 1024, max_pages=200)
    assert exc.value.status == 415
    assert exc.value.code == "unsupported_type"


def test_validate_upload_mime_mismatch():
    with pytest.raises(UploadRejected) as exc:
        validate_upload("terms.txt", "image/png", b"Hello text", max_bytes=10 * 1024 * 1024, max_pages=200)
    assert exc.value.status == 415
    assert exc.value.code == "mime_mismatch"


def test_validate_upload_magic_mismatch():
    with pytest.raises(UploadRejected) as exc:
        validate_upload("fake.pdf", "application/pdf", b"This is not a real PDF header", max_bytes=10 * 1024 * 1024, max_pages=200)
    assert exc.value.status == 415
    assert exc.value.code == "magic_mismatch"


def test_api_upload_rejection_problem_details(client: TestClient):
    resp = client.post(
        "/api/v1/uploads",
        files={"file": ("malicious.exe", b"binarycontent", "application/octet-stream")},
    )
    assert resp.status_code == 415
    assert resp.headers["content-type"] == "application/problem+json"
    body = resp.json()
    assert body["code"] == "unsupported_type"
    assert "type" in body
    assert "title" in body

