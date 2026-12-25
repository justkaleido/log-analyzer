from pathlib import Path

import pytest

from app.decode import decode_log
from app.parser import parse_log

PLAIN = (Path(__file__).parent / "samples" / "pytest_failures.txt").read_text()


@pytest.mark.parametrize(
    "raw",
    [
        PLAIN.encode("utf-8-sig"),
        PLAIN.encode("utf-16"),  # PowerShell 5: pytest > log.txt
        PLAIN.replace("\n", "\r\n").encode(),
        PLAIN.replace("E   ", "\x1b[31mE   ").replace("\n", "\x1b[0m\n").encode(),
        "\n".join(f"2026-12-25T10:00:00.1234567Z {line}" for line in PLAIN.split("\n")).encode(),
    ],
    ids=["utf8-bom", "utf16-powershell", "windows-newlines", "colors", "github-actions-timestamps"],
)
def test_same_result_however_the_log_was_saved(raw):
    assert parse_log(decode_log(raw)) == parse_log(PLAIN)


def test_invalid_bytes_do_not_crash():
    assert "ok" in decode_log(b"\xff\xfe\xfa ok".replace(b"\xff\xfe", b"\xfa\xfb"))


def test_timestamps_of_ordinary_application_logs_are_kept():
    text = "2026-12-25T10:00:00.123Z started\nno timestamp here"
    assert decode_log(text.encode()) == text
