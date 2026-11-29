import main  # noqa: F401
import fix_engine
import fleet_checks


def test_rules_digest_non_empty_and_shorter():
    full = fleet_checks.rules_text()
    digest = fleet_checks.rules_digest()
    assert digest, "rules_digest() should be non-empty"
    assert len(digest) < len(full) * 0.4, (
        "digest should be < 35%% of full rules_text length: %d vs %d" % (len(digest), len(full))
    )
    assert "Fleet rules (digest; the full text is checked by CI and the reviewers):" in digest
    assert any(line.startswith("1. ") for line in digest.splitlines()), (
        "digest should contain at least one line starting with '1. '"
    )


def test_rules_digest_max_chars():
    digest = fleet_checks.rules_digest(500)
    assert len(digest) <= 500, "rules_digest(500) should be <= 500 chars"


def test_fix_body_for_coder_with_digest_true(monkeypatch):
    full = fleet_checks.rules_text()
    fix_body = "ISSUE\n\n" + full + "\n\nTAIL"
    monkeypatch.setattr(fix_engine, "load_config", lambda: {"fix_prompt_rules_digest": True})
    result = fix_engine._fix_body_for_coder(fix_body, "ISSUE")
    assert "TAIL" in result
    assert "ISSUE" in result
    assert full not in result


def test_fix_body_for_coder_with_digest_false(monkeypatch):
    full = fleet_checks.rules_text()
    fix_body = "ISSUE\n\n" + full + "\n\nTAIL"
    monkeypatch.setattr(fix_engine, "load_config", lambda: {"fix_prompt_rules_digest": False})
    result = fix_engine._fix_body_for_coder(fix_body, "ISSUE")
    assert result == fix_body


def test_digest_keeps_wrapped_and_bullet_wording():
    """Rules whose substance sits on later lines still carry it, and no line is empty after the title."""
    d = fleet_checks.rules_digest()
    vault = [ln for ln in d.splitlines() if "Credentials go in the vault" in ln][0]
    assert "vault" in vault.split(":", 1)[1].lower()
    tenant = [ln for ln in d.splitlines() if "Everything is tenant-scoped" in ln][0]
    assert tenant.split(":", 1)[1].strip()


def test_digest_includes_unbolded_rules():
    """The AB section's rules have no bold title; they still reach the coder."""
    d = fleet_checks.rules_digest()
    assert "0.90 confidence bar" in d and "config knob" in d


def test_digest_keeps_bullets_after_a_colon():
    """The caching rule's requirements sit in bullets after a colon; they must reach the coder."""
    d = fleet_checks.rules_digest()
    line = [ln for ln in d.splitlines() if "Caching contract" in ln][0]
    assert "in-memory cache" in line


def test_rules_quoted_in_the_issue_do_not_block_the_issue_cap(monkeypatch):
    """Rules pasted into the issue are left alone and the issue prefix is still capped."""
    full = fleet_checks.rules_text()
    issue = "X" * 500 + full
    monkeypatch.setattr(fix_engine, "load_config",
                        lambda: {"fix_prompt_rules_digest": True, "fix_prompt_issue_chars": 1000})
    out = fix_engine._fix_body_for_coder(issue + "\n\n" + full + "\n\nTAIL", issue)
    assert out.endswith("TAIL") and len(out) < len(issue) + len(full)
