"""Find failing tests in a log using plain rules.

Order matters: the most structured format is tried first, and stack traces are
the last resort because they carry no test names.
"""

import re
from collections import Counter
from collections.abc import Callable
from functools import partial

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from app.models import Failure, ParsedLog
from app.redact import redact

MAX_EXCERPT_LINES = 120
MAX_EXCERPT_CHARS = 8_000
MAX_LINE_CHARS = 1_000
MAX_FAILURES = 500


class InvalidLog(ValueError):
    """The file claims to be a format we know, but cannot be read as one."""


class Found:
    """Counts every failure, but keeps only the first ones.

    A 5 MB log can hold over 100,000 tiny failures. Keeping them all needs
    hundreds of megabytes and helps nobody.
    """

    def __init__(self) -> None:
        self.failures: list[Failure] = []
        self.total = 0

    def add(self, build: Callable[[str], Failure]) -> None:
        self.total += 1
        if self.total <= MAX_FAILURES:
            self.failures.append(build(f"F{self.total}"))

    def warnings(self) -> list[str]:
        if self.total <= MAX_FAILURES:
            return []
        return [f"Only the first {MAX_FAILURES} of {self.total} failures are listed."]


def parse_log(text: str) -> ParsedLog:
    if re.match(r"\s*(<\?xml|<testsuites?\b)", text):
        return parse_junit_xml(text)
    text = clip_long_lines(text)
    if looks_like_pytest(text):
        return parse_pytest(text)
    return parse_stack_traces(text)


def clip_long_lines(text: str) -> str:
    """One giant line would make the patterns below very slow."""
    return re.sub(rf"(?m)^(.{{{MAX_LINE_CHARS}}}).+$", r"\1 [line cut]", text)


def clean_line(text: str) -> str:
    return redact(clip_long_lines(text.split("\n")[0]))


def clean_excerpt(text: str) -> str:
    # Hide secrets before shortening: cutting a private key in half would
    # remove the header that makes it recognisable.
    return shorten(redact(clip_long_lines(text)))


def shorten(text: str) -> str:
    """Keep the start and the end: setup is at the top, the error at the bottom."""
    lines = text.strip("\n").split("\n")
    if len(lines) > MAX_EXCERPT_LINES:
        half = MAX_EXCERPT_LINES // 2
        omitted = len(lines) - 2 * half
        lines = [*lines[:half], f"... [{omitted} lines omitted] ...", *lines[-half:]]
    text = "\n".join(lines)
    if len(text) > MAX_EXCERPT_CHARS:
        half = MAX_EXCERPT_CHARS // 2
        omitted = len(text) - 2 * half
        text = f"{text[:half]}\n... [{omitted} characters omitted] ...\n{text[-half:]}"
    return text


# --- JUnit XML ---------------------------------------------------------------


def parse_junit_xml(text: str) -> ParsedLog:
    try:
        # The text is already decoded, so an encoding declaration would be wrong.
        root = ElementTree.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", text))
    except (ElementTree.ParseError, DefusedXmlException) as error:
        raise InvalidLog(f"This looks like XML but cannot be read: {error}") from error

    found = Found()
    cases = list(root.iter("testcase"))
    for case in cases:
        for problem in [*case.findall("failure"), *case.findall("error")]:
            found.add(partial(junit_failure, case=case, problem=problem))
    if found.total:
        return ParsedLog(
            format="junit_xml",
            outcome="failures_found",
            failures=found.failures,
            warnings=found.warnings(),
        )

    # A suite can fail outside any test, for example while starting up.
    suites = [root, *root.iter("testsuite")]
    if any(suite.get(key, "0") not in ("", "0") for suite in suites for key in ("failures", "errors")):
        warning = "The report counts failures or errors, but does not say which tests they belong to."
    elif not any(case.find("skipped") is None for case in cases):
        warning = "The report contains no tests that ran, so there is nothing to judge."
    else:
        return ParsedLog(format="junit_xml", outcome="passed")
    return ParsedLog(format="junit_xml", outcome="unrecognized", warnings=[warning])


def junit_failure(failure_id: str, case, problem) -> Failure:
    details = (problem.text or "").strip("\n")
    message = clean_line(problem.get("message") or details.strip())
    name = case.get("name") or "unnamed test"
    if case.get("classname"):
        name = f"{case.get('classname')}.{name}"
    file, line = junit_place(case, details)
    return Failure(
        id=failure_id,
        test_name=clean_line(name),
        error_type=problem.get("type") or error_type_of(message),
        message=message,
        file=file,
        line=line,
        excerpt=clean_excerpt(details) or message,
    )


def junit_place(case, details: str) -> tuple[str | None, int | None]:
    """Most tools leave the line out of the report, but the stack trace has it."""
    if places := pytest_places(details.split("\n")) or python_places(details):
        return best_place(places)
    if java := JAVA_FRAME.search(details):
        return java.group(1), int(java.group(2))
    line = case.get("line") or ""
    return case.get("file"), int(line) if line.isdigit() else None


def pytest_places(lines: list[str]) -> list[tuple[str, int]]:
    return [(m.group(1), int(m.group(2))) for line in lines if (m := PYTEST_LOCATION.match(line))]


def python_places(text: str) -> list[tuple[str, int]]:
    return [(file, int(line)) for file, line in PYTHON_FRAME.findall(text)]


def best_place(places: list[tuple[str, int]]) -> tuple[str | None, int | None]:
    """The last place is where the error was raised. A line inside a library is
    less useful than the last line of the project's own code."""
    own_code = [place for place in places if not LIBRARY_PATH.search(place[0])]
    return (own_code or places or [(None, None)])[-1]


def error_type_of(message: str) -> str:
    # pytest shortens `AssertionError: assert 1 == 2` to `assert 1 == 2`.
    if message.startswith("assert "):
        return "AssertionError"
    match = re.search(r"\b((?:\w+\.)*\w*(?:Error|Exception|Failure|Failed))\b", message)
    return match.group(1) if match else "Unknown"


# --- pytest console output ---------------------------------------------------

PYTEST_TOTALS = re.compile(
    r"^=*\s*((?=.*(?:passed|failed|errors?|skipped|deselected|no tests ran))"
    r"(?:no tests ran|\d+ [a-z ]+?)(?:, \d+ [a-z ]+?)*) in [\d.]+s\b.*$",
    re.MULTILINE,
)
PYTEST_SECTION = re.compile(
    r"^=+ (?:(FAILURES|ERRORS)|(?:PASSES|XPASSES|warnings summary.*|short test summary info|"
    r"slowest .*|tests coverage|rerun test summary info|\d+ (?:failed|passed|error).*)) =+$"
)
PYTEST_HEADING = re.compile(r"^_+ (?![_ ]+$)(.+?) _+$")
PYTEST_LOCATION = re.compile(r"^(\S.*?\.py):(\d+): ")
LIBRARY_PATH = re.compile(r"site-packages|[/\\]lib[/\\]python|[/\\]Lib[/\\]|^<frozen")
PYTEST_ERROR_LINE = re.compile(r"^E   +(\S.*)$")
CHAINED_ERROR = re.compile(
    r"^(?:The above exception was the direct cause of|During handling of the above exception)"
)
PYTEST_SUMMARY_LINE = re.compile(r"^(?:FAILED|ERROR) (.+)$")


def looks_like_pytest(text: str) -> bool:
    return bool(
        re.search(r"^=+ (test session starts|FAILURES|ERRORS) =+$", text, re.MULTILINE)
        or PYTEST_TOTALS.search(text)
    )


def parse_pytest(text: str) -> ParsedLog:
    found = Found()
    explained: Counter[str] = Counter()
    for heading, block in pytest_blocks(text):
        found.add(partial(pytest_failure, heading=heading, block=block))
        explained[re.sub(r"^ERROR (at \w+ of|collecting) ", "", heading)] += 1

    # `--tb=no` and `--tb=line` leave some failures only in the short summary.
    for line in text.split("\n"):
        if match := PYTEST_SUMMARY_LINE.match(line):
            test_id, _, message = match.group(1).partition(" - ")
            path, _, test = test_id.partition("::")
            if " " in path or not path.endswith(".py"):
                continue
            name = test.replace("::", ".") or path
            if explained[name]:
                explained[name] -= 1
                continue
            found.add(partial(summary_failure, name=name, path=path, message=message, line=line))

    totals = PYTEST_TOTALS.findall(text)
    warnings = found.warnings()
    if not totals:
        warnings.append("The log has no final pytest totals line, so the run may have been cut short.")
        outcome = "failures_found" if found.total else "unrecognized"
        return ParsedLog(format="pytest", outcome=outcome, failures=found.failures, warnings=warnings)

    # pytest's own count is an independent check on this parser.
    counts = {word.rstrip("s"): int(n) for n, word in re.findall(r"(\d+) ([a-z ]+)", totals[-1])}
    expected = counts.get("failed", 0) + counts.get("error", 0)
    if expected != found.total:
        warnings.append(
            f"pytest reported {expected} failures or errors, but {found.total} were found in the log."
        )
    if found.total:
        outcome = "failures_found"
    elif expected == 0 and counts.get("passed", 0) > 0:
        outcome = "passed"
    else:
        outcome = "unrecognized"
        warnings = warnings or ["No test passed or failed in this run, so there is nothing to judge."]
    return ParsedLog(format="pytest", outcome=outcome, failures=found.failures, warnings=warnings)


def summary_failure(failure_id: str, name: str, path: str, message: str, line: str) -> Failure:
    return Failure(
        id=failure_id,
        test_name=redact(name),
        error_type=error_type_of(message),
        message=redact(message),
        file=path,
        excerpt=redact(line),
    )


def pytest_blocks(text: str) -> list[tuple[str, list[str]]]:
    """Split the FAILURES and ERRORS sections into (heading, lines) pairs."""
    blocks: list[tuple[str, list[str]]] = []
    inside = False
    width = 0
    current: list[str] | None = None
    for line in text.split("\n"):
        if section := PYTEST_SECTION.match(line):
            inside = section.group(1) is not None
            width = len(line)
            current = None
        # pytest pads headings to the full width; a test's own output rarely does.
        elif inside and len(line) >= width - 1 and (heading := PYTEST_HEADING.match(line)):
            current = []
            blocks.append((heading.group(1), current))
        elif current is not None:
            current.append(line)
    return blocks


def pytest_failure(failure_id: str, heading: str, block: list[str]) -> Failure:
    # After "raise X from Y", pytest prints Y first. X is what failed the test.
    chain_starts = [i for i, line in enumerate(block) if CHAINED_ERROR.match(line)]
    final_error = block[chain_starts[-1] :] if chain_starts else block
    error_lines = [m.group(1) for line in final_error if (m := PYTEST_ERROR_LINE.match(line))]
    places = pytest_places(block)
    if error_lines:
        message = error_lines[0]
        error_type = error_type_of(message)
    else:  # `--tb=native` prints an ordinary Python traceback
        trace = PYTHON_TRACE.search("\n".join(final_error))
        message = (trace.group("message") or "") if trace else ""
        error_type = trace.group("error") if trace else "Unknown"
        places = python_places("\n".join(final_error))
    file, line = best_place(places)
    return Failure(
        id=failure_id,
        test_name=redact(heading),
        error_type=error_type,
        message=redact(message),
        file=file,
        line=line,
        excerpt=clean_excerpt("\n".join(block)),
    )


# --- Bare Python and Java stack traces ---------------------------------------

# `++` never gives text back once matched. Without it, a crafted 1 MB log could
# keep these patterns busy for hours.
PYTHON_TRACE = re.compile(
    r"^Traceback \(most recent call last\):\n(?:[ \t].*\n|\n)++(?P<error>[\w.]+)(?:: (?P<message>.*))?$",
    re.MULTILINE,
)
JAVA_TRACE = re.compile(
    r"^(?:\[ERROR\] )?(?:Exception in thread \"[^\"]*\" )?"
    r"(?P<error>(?:\w+\.)+\w*(?:Error|Exception|Failure)\w*)(?:: (?P<message>.*))?\n"
    r"(?:.*\n){0,20}?"  # the rest of a message that spans several lines
    r"(?:[ \t]++at .+(?:\n|$)|[ \t]*+\.\.\. \d+ more(?:\n|$)|Caused by: .*(?:\n|$))++",
    re.MULTILINE,
)
PYTHON_FRAME = re.compile(r'File "(.+?)", line (\d+)')
JAVA_FRAME = re.compile(r"at .*\((\w+\.(?:java|kt|scala)):(\d+)\)")


def parse_stack_traces(text: str) -> ParsedLog:
    found = Found()
    for trace in python_traces(text):
        error = list(PYTHON_TRACE.finditer(trace))[-1]
        place = best_place(python_places(error.group(0)))
        found.add(partial(trace_failure, error=error, excerpt=trace, place=place))
    for match in JAVA_TRACE.finditer(text):
        frame = JAVA_FRAME.search(match.group(0))  # Java prints the raising frame first
        place = (frame.group(1), int(frame.group(2))) if frame else (None, None)
        found.add(partial(trace_failure, error=match, excerpt=match.group(0), place=place))
    if found.total:
        return ParsedLog(
            format="stack_trace",
            outcome="failures_found",
            failures=found.failures,
            warnings=["Only stack traces were found, so test names are unknown.", *found.warnings()],
        )
    return ParsedLog(
        format="unknown",
        outcome="unrecognized",
        warnings=[
            "No known test output was found. This does not mean the tests passed. "
            "Upload pytest output or a JUnit XML report."
        ],
    )


def python_traces(text: str) -> list[str]:
    """Return each traceback, keeping chained ones ("raise X from Y") together."""
    spans: list[tuple[int, int]] = []
    for match in PYTHON_TRACE.finditer(text):
        between = text[spans[-1][1] : match.start()].strip() if spans else ""
        if CHAINED_ERROR.match(between) and "\n" not in between:
            spans[-1] = (spans[-1][0], match.end())
        else:
            spans.append(match.span())
    return [text[start:end] for start, end in spans]


def trace_failure(
    failure_id: str, error: re.Match, excerpt: str, place: tuple[str | None, int | None]
) -> Failure:
    return Failure(
        id=failure_id,
        test_name="unknown test",
        error_type=error.group("error"),
        message=redact(error.group("message") or ""),
        file=place[0],
        line=place[1],
        excerpt=clean_excerpt(excerpt),
    )
