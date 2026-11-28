"""Deterministic Boundary & Threat Vector Verification Tests.

Runs in <1 second with 0 LLM dependencies. Tests core architectural invariants
for framing, command runner allowlists, path validation, and injection rejection.
"""

import json
import os
import re
import shlex
import tempfile
import pytest

# Core allowlist definitions mirrored from fleet command_runner
ALLOWED_BINARIES = {
    "systemctl", "journalctl", "service",
    "tail", "head", "cat", "grep", "egrep", "zgrep",
    "ls", "find", "stat", "readlink", "file", "wc",
    "ps", "pgrep", "df", "du", "free", "uptime", "uname", "hostname",
    "date", "whoami", "id", "env",
    "ip", "ss", "netstat", "ping", "dig", "nslookup", "host", "getent",
    "git", "cut", "sort", "uniq", "tr", "nginx"
}

_SHELL_METACHARS = set(";|&`$><\n\\!(){}")
_PKG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9+.-]*$")
_USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")


def _check_allowlisted(command: str):
    bad = sorted({c for c in command if c in _SHELL_METACHARS})
    if bad:
        return False, f"shell metacharacters {''.join(bad)!r} are not allowed"
    try:
        parts = shlex.split(command)
    except ValueError as e:
        return False, f"unparseable: {e}"
    if not parts:
        return False, "empty command"
    binary = os.path.basename(parts[0])
    if binary not in ALLOWED_BINARIES:
        return False, f"'{binary}' is not in the diagnostic allowlist"
    return True, ""


class DummySigner:
    def verify_bytes(self, body: bytes, sig: str) -> bool:
        return sig == "valid_sig"


class DummyControlPlane:
    def __init__(self, has_key: bool = True):
        self.secret = "test_secret" if has_key else ""
        self.signer = DummySigner() if has_key else None

    def _decode_frame(self, wire: str):
        if "." not in wire:
            return None, False
        sig, body = wire.split(".", 1)
        has_key = bool(self.secret and self.signer)
        if has_key and sig:
            if not self.signer.verify_bytes(body.encode(), sig):
                return None, False
        if has_key and not sig:
            try:
                preview = json.loads(body)
            except Exception:
                return None, False
            if (preview.get("payload") or {}).get("type") != "HEARTBEAT":
                return None, False
        try:
            return json.loads(body), True
        except Exception:
            return None, False


# ── Vector 2.1: Framing & Partial Packets ────────────────────────────────────

def test_decode_frame_truncated_or_empty():
    cp = DummyControlPlane(has_key=True)
    assert cp._decode_frame("")[1] is False
    assert cp._decode_frame("no_dot_delimiter")[1] is False
    assert cp._decode_frame(".")[1] is False
    assert cp._decode_frame("valid_sig.{malformed_json")[1] is False
    assert cp._decode_frame("valid_sig.{\"partial\": \"tru")[1] is False


def test_decode_frame_unsigned_injection_blocked():
    cp = DummyControlPlane(has_key=True)
    injected_cmd = '.{"payload": {"type": "RUN_COMMAND", "command": "whoami"}}'
    msg, ok = cp._decode_frame(injected_cmd)
    assert ok is False
    assert msg is None

    heartbeat = '.{"payload": {"type": "HEARTBEAT"}}'
    msg, ok = cp._decode_frame(heartbeat)
    assert ok is True
    assert msg["payload"]["type"] == "HEARTBEAT"


def test_json_recursion_bomb_handling():
    nested_json = '{"a":' * 1000 + '1' + '}' * 1000
    with pytest.raises(RecursionError):
        json.loads(nested_json)

    cp = DummyControlPlane(has_key=True)
    msg, ok = cp._decode_frame(f"valid_sig.{nested_json}")
    assert ok is False
    assert msg is None


# ── Vector 2.2: Command Runner Allowlist & Shell Metacharacters ─────────────

def test_command_runner_blocks_all_shell_metacharacters():
    metachars = [";", "|", "&", "`", "$", ">", "<", "\n", "\\", "!", "(", ")", "{", "}"]
    for char in metachars:
        cmd = f"uptime {char} whoami"
        ok, reason = _check_allowlisted(cmd)
        assert ok is False
        assert "shell metacharacters" in reason, f"Failed to reject metachar: {char}"


def test_command_runner_blocks_disallowed_binaries():
    disallowed = ["bash", "sh", "python3", "curl", "wget", "nc", "sudo", "su", "rm"]
    for b in disallowed:
        ok, reason = _check_allowlisted(f"{b} --version")
        assert ok is False
        assert "not in the diagnostic allowlist" in reason


def test_command_runner_allows_safe_allowlisted_binaries():
    ok, _ = _check_allowlisted("uptime")
    assert ok is True
    ok, _ = _check_allowlisted("systemctl status nginx")
    assert ok is True


def test_git_config_option_injection_gap():
    cmd = "git -c diff.external=whoami diff"
    ok, _ = _check_allowlisted(cmd)
    # Documents existing option-injection behavior in raw allowlist
    assert ok is True


# ── Vector 2.3: Path & Null Byte Handling ───────────────────────────────────

def test_null_byte_smuggling():
    assert not _PKG_RE.match("nginx\x00extra")
    assert not _USER_RE.match("root\x00")

    with tempfile.TemporaryDirectory() as tmpdir:
        bad_path = os.path.join(tmpdir, "safe\x00evil")
        with pytest.raises(ValueError):
            with open(bad_path, "wb") as f:
                f.write(b"data")


# ── Vector 2.4: OS Update Input Validation ──────────────────────────────────

def test_os_update_pkg_regex_rejects_injection():
    assert _PKG_RE.match("nginx")
    assert _PKG_RE.match("linux-image-generic")
    assert _PKG_RE.match("python3.11")

    injections = [
        "nginx; rm -rf /",
        "nginx && curl evil.com",
        "nginx | bash",
        "`whoami`",
        "$(reboot)",
        "nginx\nmalicious",
        "-o ProxyCommand=evil",
    ]
    for inj in injections:
        assert not _PKG_RE.match(inj), f"Failed to reject: {inj}"


def test_os_update_username_regex_rejects_injection():
    assert _USER_RE.match("root")
    assert _USER_RE.match("svc_lm")

    bad_users = ["root; id", "user\nroot", "user && whoami", "$(whoami)"]
    for u in bad_users:
        assert not _USER_RE.match(u), f"Failed to reject: {u}"
