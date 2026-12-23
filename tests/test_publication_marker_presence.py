"""A publication marker counts by key presence, never by truthiness, on the real processed store.

Marker values {}, None, False, 0, "" and a malformed string are all "present but uncertain" and
must refuse admission, retry, resolve and reopen before any GitHub, receipt or thread effect,
leaving the stored file byte-for-byte unchanged.
"""
import asyncio
import json

import pytest

import main  # noqa: F401 -- preserve production import order (circular with llm_client)
import config_store as storage
import fix_engine
from test_issue_admission import history  # noqa: F401 -- real store fixture
from test_route_publication_guard import EVIDENCE, ROUTES, forbid_external

BAD_MARKERS = [{}, None, False, 0, "", "garbage"]
IDS = ["empty-dict", "none", "false", "zero", "empty-str", "string"]


def seed(marker):
    """Store one held record whose marker is exactly this value."""
    storage.save_processed({"o/r:1": {"status": "awaiting_human", "reason": "held",
                                      "publication_evidence": marker}})


@pytest.mark.parametrize("marker", BAD_MARKERS, ids=IDS)
def test_unreconciled_publication_reports_presence_and_the_original_value(history, marker):
    """Present-but-falsy or malformed evidence is (True, value); the value is returned untouched."""
    seed(marker)
    assert fix_engine.unreconciled_publication("o/r:1") == (True, marker)


@pytest.mark.parametrize("marker", BAD_MARKERS, ids=IDS)
def test_refusal_text_handles_any_value_without_raising(marker):
    """Non-dict or empty evidence yields an explicit uncertain refusal, not a crash."""
    text = fix_engine._publication_refusal(marker)
    assert text.startswith("Refused") and "uncertain" in text and "reconcile" in text


def test_refusal_text_for_a_valid_marker_is_unchanged():
    """A normal marker still names its branch, commit and phase."""
    text = fix_engine._publication_refusal(EVIDENCE)
    assert "ai-fix/1" in text and "a" * 40 in text and "phase pushed" in text


@pytest.mark.parametrize("marker", BAD_MARKERS + [EVIDENCE], ids=IDS + ["valid"])
def test_admission_refuses_before_any_external_effect(history, monkeypatch, marker):
    """process_single_issue refuses, claims nothing, and leaves the stored file identical."""
    seed(marker)
    before = history.read_text()
    forbid_external(monkeypatch)
    monkeypatch.setattr(fix_engine, "_claim_issue", lambda *a: pytest.fail("no claim may be taken"))
    result = fix_engine.process_single_issue("o/r", 1)
    assert result[0] is False and "not reconciled" in result[1]
    assert history.read_text() == before
    assert json.loads(before)["o/r:1"]["publication_evidence"] == marker


@pytest.mark.parametrize("name", ["retry_issue", "resolve_issue", "reopen_issue"])
@pytest.mark.parametrize("marker", BAD_MARKERS + [EVIDENCE], ids=IDS + ["valid"])
def test_routes_refuse_with_409_and_change_nothing(history, monkeypatch, name, marker):
    """Retry, resolve and reopen return 409 with the original value; no GitHub/receipt/thread; no write."""
    seed(marker)
    before = history.read_text()
    forbid_external(monkeypatch)
    response = asyncio.run(ROUTES[name]())
    assert response.status_code == 409, (name, response.body)
    assert json.loads(response.body)["publication"] == marker
    assert b"reconcile" in response.body
    assert history.read_text() == before
    assert fix_engine._claim_issue("o/r:1")
    fix_engine._release_issue("o/r:1")


def test_absent_marker_is_not_present(history):
    """No key (or no record) is the only (False, None) answer; reading writes nothing."""
    storage.save_processed({"o/r:1": {"status": "failed"}})
    before = history.read_text()
    assert fix_engine.unreconciled_publication("o/r:1") == (False, None)
    assert fix_engine.unreconciled_publication("o/r:404") == (False, None)
    assert history.read_text() == before


def test_corrupt_store_fails_closed(history):
    """An unreadable store raises instead of reporting 'no marker'."""
    history.write_text("{")
    with pytest.raises(storage.ProcessedStoreError):
        fix_engine.unreconciled_publication("o/r:1")
    assert history.read_text() == "{"
