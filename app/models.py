"""The shapes of data the API returns."""

from typing import Literal

from pydantic import BaseModel, Field


class Failure(BaseModel):
    """One failing test, exactly as the log describes it. No AI involved."""

    id: str
    test_name: str
    error_type: str
    message: str
    file: str | None = None
    line: int | None = None
    excerpt: str = Field(description="The part of the log that belongs to this failure")


class ParsedLog(BaseModel):
    format: Literal["pytest", "junit_xml", "stack_trace", "unknown"]
    # "unrecognized" is deliberately different from "passed": not finding a
    # failure is only good news if we also found proof that tests ran and passed.
    outcome: Literal["failures_found", "passed", "unrecognized"]
    failures: list[Failure] = []
    warnings: list[str] = []
