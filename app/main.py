"""The web API."""

from threading import Semaphore
from typing import Annotated

from fastapi import FastAPI, File, HTTPException, Query, UploadFile

from app.decode import decode_log
from app.explain import explain as explain_failures
from app.models import Analysis, ParsedLog, Report
from app.parser import InvalidLog, parse_log

MAX_UPLOAD_BYTES = 5 * 1024 * 1024

# Reading a large log can take over 100 MB of memory for a moment, so only two
# are read at the same time. Other uploads wait. AI calls are not limited.
reading_slots = Semaphore(2)

app = FastAPI(title="Test-failure log analyzer")


# `async` keeps this off the worker threads. Otherwise 40 slow AI calls would use
# them all up, and Kubernetes would restart a pod that is only busy.
@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


# A plain `def` runs in a worker thread, so a slow analysis does not block
# other uploads.
@app.post("/analyze")
def analyze(
    file: Annotated[UploadFile, File(description="Pytest output or a JUnit XML report")],
    explain: Annotated[bool, Query(description="Set to false to skip the AI call")] = True,
) -> Report:
    with reading_slots:
        parsed = read_upload(file)

    if explain:
        analysis = explain_failures(parsed.failures)
    else:
        analysis = Analysis(status="skipped", detail="The AI explanation was turned off for this request.")
    return Report(**parsed.model_dump(), analysis=analysis)


def read_upload(file: UploadFile) -> ParsedLog:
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
