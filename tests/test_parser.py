import time
from pathlib import Path

import pytest

from app.decode import decode_log
from app.parser import MAX_FAILURES, InvalidLog, parse_log, shorten

SAMPLES = Path(__file__).parent / "samples"


def parse_sample(name):
    return parse_log(decode_log((SAMPLES / name).read_bytes()))


def by_name(result):
    return {failure.test_name: failure for failure in result.failures}


def test_pytest_failures_are_found_with_place_and_error():
    result = parse_sample("pytest_failures.txt")

    assert (result.format, result.outcome, result.warnings) == ("pytest", "failures_found", [])
    assert [(f.test_name, f.error_type, f.line) for f in result.failures] == [
        ("ERROR at setup of test_order_saved", "ConnectionRefusedError", 18),
        ("TestCart.test_total", "AssertionError", 23),
        ("TestCart.test_parse[{bad json}]", "json.decoder.JSONDecodeError", 27),
        ("test_config", "KeyError", 31),
        ("test_diff", "AssertionError", 43),
    ]
    assert "loading config" in by_name(result)["test_config"].excerpt


@pytest.mark.parametrize(
    "sample",
    [
        "pytest_failures.txt",
        "pytest_short_tracebacks.txt",
        "pytest_line_tracebacks.txt",
        "pytest_native_tracebacks.txt",
        "pytest_no_tracebacks.txt",
    ],
)
def test_every_pytest_traceback_style_gives_all_five_failures(sample):
    result = parse_sample(sample)

    assert len(result.failures) == 5
    assert result.warnings == []
    assert by_name(result)["TestCart.test_total"].error_type == "AssertionError"
    assert by_name(result)["test_config"].error_type == "KeyError"


def test_error_in_library_code_points_to_the_projects_own_line():
    failure = by_name(parse_sample("pytest_failures.txt"))["TestCart.test_parse[{bad json}]"]
    assert (failure.file, failure.line) == ("tests/test_checkout.py", 27)


def test_output_printed_by_a_test_is_not_mistaken_for_a_heading():
    result = parse_sample("pytest_tricky.txt")

    assert result.warnings == []  # the count matches pytest's own total
    assert len(result.failures) == 9
    assert "not a heading" not in by_name(result)
    assert "___ not a heading ___" in by_name(result)["test_both"].excerpt


def test_chained_exception_reports_the_final_error():
    assert by_name(parse_sample("pytest_tricky.txt"))["test_chain"].error_type == "ValueError"

    result = parse_sample("python_chained_trace.txt")
    assert [(f.error_type, f.file, f.line) for f in result.failures] == [("ValueError", "b.py", 5)]
    assert "KeyError" in result.failures[0].excerpt


def test_java_stack_traces():
    result = parse_sample("java_stack_traces.txt")
    assert [(f.error_type, f.file, f.line) for f in result.failures] == [
        ("java.lang.IllegalStateException", "Cart.java", 42),
        ("org.opentest4j.AssertionFailedError", "CartTest.java", 30),
    ]
    assert "Caused by: java.net.ConnectException" in result.failures[0].excerpt


def test_junit_xml_failures_and_errors():
    result = parse_sample("junit_failures.xml")
    assert result.format == "junit_xml"
    assert [f.error_type for f in result.failures] == [
        "AssertionError",
        "json.decoder.JSONDecodeError",
        "KeyError",
        "ConnectionRefusedError",
        "AssertionError",
    ]
    assert [f.line for f in result.failures] == [23, 27, 31, 18, 43]


# "No failures found" must never be reported as "passed" without proof.


def test_passed_needs_proof():
    assert parse_sample("pytest_passed.txt").outcome == "passed"
    assert parse_log('<testsuite><testcase name="a"/></testsuite>').outcome == "passed"


@pytest.mark.parametrize(
    "text",
    [
        "hello, this is not a test log",
        "<testsuite></testsuite>",
        '<testsuite><testcase name="a"><skipped/></testcase></testsuite>',
        '<testsuite errors="1"><testcase name="a"/></testsuite>',
        "===== test session starts =====\ncollected 3 items\n",
        "===== test session starts =====\n===== 2 skipped in 0.01s =====",
    ],
)
def test_no_proof_means_unrecognized_with_a_warning(text):
    result = parse_log(text)
    assert result.outcome == "unrecognized"
    assert result.warnings


def test_run_where_nothing_was_selected_is_not_a_pass():
    assert parse_sample("pytest_nothing_ran.txt").outcome == "unrecognized"


def test_count_mismatch_is_reported():
    text = (SAMPLES / "pytest_failures.txt").read_text().replace("4 failed", "6 failed")
    assert parse_log(text).warnings == ["pytest reported 7 failures or errors, but 5 were found in the log."]


def test_log_that_was_cut_short_keeps_failures_and_warns():
    text = (SAMPLES / "pytest_failures.txt").read_text().split("___ test_config")[0]
    result = parse_log(text)
    assert result.outcome == "failures_found"
    assert "cut short" in result.warnings[0]


@pytest.mark.parametrize(
    "text",
    [
        "<testsuite><testcase",
        '<!DOCTYPE x [<!ENTITY a "aaaa">]><testsuite><testcase name="&a;"/></testsuite>',
        '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a SYSTEM "file:///etc/passwd">]>'
        '<testsuite><testcase name="&a;"/></testsuite>',
    ],
)
def test_broken_or_hostile_xml_is_never_reported_as_a_result(text):
    try:
        assert parse_log(text).outcome == "unrecognized"
    except InvalidLog:
        pass


def test_hostile_log_does_not_hang_the_parser():
    started = time.perf_counter()
    parse_log("Traceback (most recent call last):\n" * 1_000 + "    x\n" * 100_000)
    parse_log("a.bException: x\n" * 100_000)
    parse_log("=== test session starts ===\nFAILED " + "a.py" * 20_000 + " x x")
    for text in ("eyJ-" * 100_000, "a." * 200_000, "a" * 1_000_000):
        parse_log(
            f'<testsuite><testcase name="t"><failure message="{text}">{text}</failure></testcase></testsuite>'
        )
    assert time.perf_counter() - started < 5


def test_private_key_in_a_long_excerpt_is_hidden_completely():
    key = "-----BEGIN PRIVATE KEY-----\n" + "KEYBODY\n" * 300 + "-----END PRIVATE KEY-----"
    report = f'<testsuite><testcase name="t"><failure message="x">{key}</failure></testcase></testsuite>'
    assert "KEYBODY" not in parse_log(report).failures[0].excerpt


@pytest.mark.parametrize(
    "text",
    [
        "<testsuite>" + '<testcase name="t"><failure message="no"/></testcase>' * 1_200 + "</testsuite>",
        "=== FAILURES ===\n" + "________ t ________\nE   KeyError: 1\n" * 1_200 + "=== 1200 failed in 1s ===",
        "Traceback (most recent call last):\n  boom\nKeyError: 1\n" * 1_200,
    ],
    ids=["junit", "pytest", "stack-traces"],
)
def test_only_the_first_failures_are_kept_but_all_are_counted(text):
    result = parse_log(text)
    assert len(result.failures) == MAX_FAILURES
    assert result.warnings[-1] == f"Only the first {MAX_FAILURES} of 1200 failures are listed."


def test_long_excerpts_keep_start_and_end_and_say_what_was_dropped():
    text = shorten("\n".join(f"line {n}" for n in range(500)))
    assert text.startswith("line 0\n")
    assert text.endswith("line 499")
    assert "[380 lines omitted]" in text
    assert len(shorten("x" * 1_000_000)) < 9_000
