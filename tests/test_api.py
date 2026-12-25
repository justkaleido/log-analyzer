from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main

SAMPLES = Path(__file__).parent / "samples"
client = TestClient(main.app)


def upload(content: bytes, **params):
    return client.post("/analyze", files={"file": ("log.txt", content)}, params=params)


def test_health():
    assert client.get("/health").json() == {"status": "ok"}


def test_upload_returns_the_failures():
    response = upload((SAMPLES / "pytest_failures.txt").read_bytes())
    assert response.status_code == 200
    assert len(response.json()["failures"]) == 5


@pytest.mark.parametrize("content", [b"", b"  \n\n"])
def test_empty_file_is_rejected(content):
    response = upload(content)
    assert response.status_code == 422
    assert response.json()["detail"] == "The file is empty."


def test_missing_file_is_rejected():
    assert client.post("/analyze").status_code == 422


def test_broken_xml_is_rejected_with_a_reason():
    response = upload(b"<testsuite><testcase")
    assert response.status_code == 422
    assert "cannot be read" in response.json()["detail"]


def test_size_limit(monkeypatch):
    monkeypatch.setattr(main, "MAX_UPLOAD_BYTES", 10)
    assert upload(b"x" * 10).status_code == 200
    assert upload(b"x" * 11).status_code == 413


def test_ai_explanations_are_part_of_the_report(fake_claude):
    response = upload((SAMPLES / "pytest_failures.txt").read_bytes())
    assert response.json()["analysis"]["status"] == "done"
    assert len(fake_claude.requests) == 1


def test_ai_can_be_turned_off(fake_claude):
    response = upload((SAMPLES / "pytest_failures.txt").read_bytes(), explain=False)
    assert response.json()["analysis"]["status"] == "skipped"
    assert fake_claude.requests == []


def test_ai_outage_still_returns_the_failures(fake_claude):
    fake_claude.status = 500
    response = upload((SAMPLES / "pytest_failures.txt").read_bytes())
    assert response.status_code == 200
    assert len(response.json()["failures"]) == 5
    assert response.json()["analysis"]["status"] == "failed"


def test_secrets_reach_neither_the_user_nor_the_ai(fake_claude):
    response = upload((SAMPLES / "pytest_tricky.txt").read_bytes())
    assert "hunter2" in (SAMPLES / "pytest_tricky.txt").read_text()
    assert "hunter2" not in response.text
    assert "hunter2" not in str(fake_claude.requests)
