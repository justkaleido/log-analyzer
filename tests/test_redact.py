import pytest

from app.redact import redact


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("password=hunter2", "hunter2"),
        ('"password": "two words"', "two words"),
        ("DB_PASSWORD: hunter2", "hunter2"),
        ("api_key='abc123'", "abc123"),
        ("Authorization: Bearer abcdefgh12345", "abcdefgh12345"),
        ("Authorization: Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
        ("postgres://admin:hunter2@db.test/shop", "hunter2"),
        ("key AKIAIOSFODNN7EXAMPLE used", "AKIAIOSFODNN7EXAMPLE"),
        ("sk-ant-api03-abcdefghijklmnop", "abcdefghijklmnop"),
        ("ghp_abcdefghijklmnopqrstuvwxyz0123456789", "abcdefghijklmnop"),
        ("eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl", "c2lnbmF0dXJl"),
        ("-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----", "MIIabc"),
    ],
)
def test_secrets_are_hidden(text, secret):
    assert secret not in redact(text)
    assert "[REDACTED]" in redact(text)


@pytest.mark.parametrize(
    "text",
    [
        "assert token == 'expected'",
        "KeyError: 'timeout'",
        "tests/test_token.py:12: AssertionError",
        "http://localhost:8080/path@home",
        "a basic test of the login page",
    ],
)
def test_ordinary_text_is_left_alone(text):
    assert redact(text) == text
