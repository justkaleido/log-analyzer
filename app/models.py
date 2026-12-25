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


class Explanation(BaseModel):
    """The AI's opinion about one or more failures that share the same error."""

    failure_ids: list[str]
    category: Literal["product_bug", "test_bug", "environment", "unknown"]
    likely_cause: str
    suggested_fix: str
    confidence: Literal["low", "medium", "high"]
    evidence: list[str] = Field(description="Log lines the AI says support its explanation")
    invented_evidence: list[str] = Field(description="Lines the AI quoted that are not in the log")
    trusted: bool = Field(
        description="False if a quote was invented or none was given. True does not prove the cause is right."
    )


class Analysis(BaseModel):
    status: Literal["done", "skipped", "failed"]
    detail: str | None = None
    model: str | None = None
    explanations: list[Explanation] = []


class Report(ParsedLog):
    analysis: Analysis
