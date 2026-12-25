import pytest

from app.explain import MAX_GROUPS, explain, group_failures
from app.models import Failure

LOG = "def test_total():\n>       assert total() == 30\nE       assert 25 == 30"


def failure(number=1, **changes):
    values = {
        "id": f"F{number}",
        "test_name": f"test_{number}",
        "error_type": "AssertionError",
        "message": "assert 25 == 30",
        "file": "tests/test_cart.py",
        "line": 23,
        "excerpt": LOG,
    }
    return Failure(**{**values, **changes})


def answer(group_id="G1", evidence=("E       assert 25 == 30",)):
    return {
        "group_id": group_id,
        "category": "unknown",
        "likely_cause": "The total is 25, not 30.",
        "suggested_fix": "Check the discount.",
        "confidence": "medium",
        "evidence": list(evidence),
    }


def test_explanation_backed_by_the_log_is_trusted(fake_claude):
    fake_claude.explanations = [answer()]
    result = explain([failure()])

    assert (result.status, result.detail, result.model) == ("done", None, "claude-opus-5-6")
    assert result.explanations[0].failure_ids == ["F1"]
    assert result.explanations[0].trusted is True


def test_invented_quote_is_flagged(fake_claude):
    made_up = "ConnectionError: database is down"
    fake_claude.explanations = [answer(evidence=["E       assert 25 == 30", made_up])]
    explanation = explain([failure()]).explanations[0]

    assert explanation.trusted is False
    assert explanation.invented_evidence == [made_up]


def test_error_message_from_a_junit_report_may_be_quoted(fake_claude):
    fake_claude.explanations = [answer(evidence=["AssertionError: total was wrong"])]
    result = explain([failure(message="total was wrong", excerpt="at line 23")])
    assert result.explanations[0].trusted is True


@pytest.mark.parametrize("evidence", [[], ["  "], ["E"]])
def test_answer_without_a_quote_is_not_trusted(fake_claude, evidence):
    fake_claude.explanations = [answer(evidence=evidence)]
    assert explain([failure()]).explanations[0].trusted is False


def test_different_spacing_in_a_quote_is_fine(fake_claude):
    fake_claude.explanations = [answer(evidence=["E assert 25 == 30"])]
    assert explain([failure()]).explanations[0].trusted is True


def test_unknown_and_repeated_groups_are_dropped_and_missing_ones_reported(fake_claude):
    fake_claude.explanations = [answer("G1"), answer("G1"), answer("G99")]
    result = explain([failure(1), failure(2, line=99)])

    assert [e.failure_ids for e in result.explanations] == [["F1"]]
    assert result.detail == "The AI skipped 1 of the errors it was sent."


def test_same_error_at_the_same_place_is_one_group():
    assert len(group_failures([failure(1), failure(2)])) == 1
    assert len(group_failures([failure(1), failure(2, line=99)])) == 2
    assert len(group_failures([failure(1), failure(2, message="assert 1 == 2")])) == 2


def test_failures_without_a_place_are_only_grouped_when_their_logs_match():
    first, second = failure(1, line=None), failure(2, line=None, excerpt="a different test")
    assert len(group_failures([first, second])) == 2
    assert len(group_failures([first, failure(3, line=None)])) == 1


def test_only_the_first_groups_are_sent_and_the_user_is_told(fake_claude):
    fake_claude.explanations = [answer(f"G{n}") for n in range(1, MAX_GROUPS + 1)]
    result = explain([failure(n, line=n) for n in range(1, 14)])

    prompt = fake_claude.requests[0]["messages"][0]["content"]
    assert '<group id="G10">' in prompt
    assert '<group id="G11">' not in prompt
    assert result.detail == "Only the first 10 of 13 different errors were sent to the AI."


def test_request_uses_the_configured_model(fake_claude, monkeypatch):
    explain([failure()])
    monkeypatch.setenv("ANALYZER_MODEL", "claude-haiku-5-5")
    explain([failure()])
    assert [r["model"] for r in fake_claude.requests] == ["claude-opus-5-6", "claude-haiku-5-5"]


def test_without_a_key_the_ai_step_is_skipped():
    result = explain([failure()])
    assert result.status == "skipped"
    assert "API key" in result.detail


def test_no_failures_means_no_call(fake_claude):
    assert explain([]).status == "skipped"
    assert fake_claude.requests == []


@pytest.mark.parametrize(
    ("status", "words"),
    [(401, "rejected"), (429, "rate limited"), (400, "(400)"), (500, "(500)")],
)
def test_api_errors_become_a_clear_message(fake_claude, status, words):
    fake_claude.status = status
    result = explain([failure()])
    assert result.status == "failed"
    assert words in result.detail


def test_unreachable_service(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")  # the base URL points at a closed port
    result = explain([failure()])
    assert (result.status, result.detail) == ("failed", "The AI service could not be reached in time.")


@pytest.mark.parametrize(
    ("stop_reason", "raw_text"),
    [
        ("max_tokens", '{"explanations": [{"group_id": "G1", "cat'),
        ("refusal", ""),
        ("schema_enforcement_failed", '{"explanations": []}'),
        ("end_turn", '{"something": "else"}'),
    ],
)
def test_unusable_answers_are_reported_as_failed(fake_claude, stop_reason, raw_text):
    fake_claude.stop_reason = stop_reason
    fake_claude.raw_text = raw_text
    assert explain([failure()]).status == "failed"
