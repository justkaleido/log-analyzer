"""Turn uploaded bytes into clean text."""

import codecs
import re

ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
CI_TIMESTAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z ?", re.MULTILINE)


def decode_log(raw: bytes) -> str:
    # Windows PowerShell 5 writes `pytest > log.txt` as UTF-16, so a plain
    # UTF-8 decode would turn a perfectly good log into noise.
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        text = raw.decode("utf-16", errors="replace")
    else:
        text = raw.decode("utf-8-sig", errors="replace")
    text = ANSI_ESCAPE.sub("", text)
    return strip_ci_timestamps(text.replace("\r\n", "\n").replace("\r", "\n"))


def strip_ci_timestamps(text: str) -> str:
    """Raw GitHub Actions logs put a timestamp in front of every line."""
    lines = [line for line in text.split("\n") if line.strip()]
    stamped = sum(bool(CI_TIMESTAMP.match(line)) for line in lines)
    return CI_TIMESTAMP.sub("", text) if lines and stamped / len(lines) > 0.9 else text
