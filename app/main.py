"""The web API."""

from typing import Annotated

from fastapi import FastAPI, File, HTTPException, UploadFile

from app.decode import decode_log
from app.models import ParsedLog
from app.parser import InvalidLog, parse_log

MAX_UPLOAD_BYTES = 5 * 1024 * 1024

app = FastAPI(title="Test-failure log analyzer")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


# A plain `def` runs in a worker thread, so a slow analysis does not block
# /health or other uploads.
@app.post("/analyze")
def analyze(file: Annotated[UploadFile, File(description="A test log or JUnit XML file")]) -> ParsedLog:
    raw = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "The file is larger than 5 MB.")
    text = decode_log(raw)
    if not text.strip():
        raise HTTPException(422, "The file is empty.")
    try:
        return parse_log(text)
    except InvalidLog as error:
        raise HTTPException(422, str(error)) from error
