"""/history renders when a remediation placeholder PR record has no 'items' key.

pr_remediate._remediate opens an empty {} record per PR before the review fills
it (and the fallback update_pr_review does the same). Jinja's subscript-miss on
such a record fell back to attribute access, so pr['items'] yielded the dict's
items() METHOD — truthy and un-iterable — which crashed the whole dashboard with
a 500 ('builtin_function_or_method' object is not iterable). The KPI tiles link
to /history?filter=<key>, so every tile click 500'd while any placeholder
record existed. The template now reads pr.get('items'), which is None (falsy)
for placeholder and legacy records.
"""
from fastapi.testclient import TestClient

import auth
import main
import routes
from app_state import state


def test_history_renders_with_items_less_pr_record(monkeypatch):
    monkeypatch.setattr(auth, "any_users", lambda: True)
    monkeypatch.setattr(auth, "verify_session", lambda token: "admin")
    monkeypatch.setattr(routes, "load_config", lambda: {"dashboard_mission_control": False})
    monkeypatch.setitem(state, "processed", {})
    monkeypatch.setitem(state, "pr_reviews", {
        # The remediation placeholder: created empty, filled once the review lands.
        "o/lm#7": {},
        # A legacy record persisted before the 'items' field existed: has the
        # display fields, no items. This is the shape that 500'd production.
        "o/lm#6": {"repo": "o/lm", "number": 6, "title": "Legacy PR", "url": "u6",
                   "reviewed_at": "2026-12-23 09:00:00"},
        # A full record, to prove findings still render.
        "o/lm#8": {"repo": "o/lm", "number": 8, "title": "PR 8", "url": "u",
                   "items": [{"title": "Null deref", "level": "error"}],
                   "reviewed_at": "2026-12-24 10:00:00"},
    })
    monkeypatch.setitem(state, "active_tasks", {})
    client = TestClient(main.app)

    resp = client.get("/history")
    assert resp.status_code == 200
    assert "Null deref" in resp.text
    # The legacy record renders (without a findings block); the placeholder is skipped.
    assert "Legacy PR" in resp.text

    # The same state must not crash the root dashboard either (same template).
    resp = client.get("/")
    assert resp.status_code == 200