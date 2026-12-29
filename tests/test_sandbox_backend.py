"""Tests for the non-Docker (bubblewrap) sandbox backend in fix_engine.

fix_engine imports heavy third-party modules at import time, so — as with
test_head_ci_conclusion.py — the functions under test are extracted from the
source with `ast` and executed in a minimal namespace. That keeps these tests
runnable on a dev machine with no Linux namespaces and no bubblewrap.
"""
import ast
import os
import tempfile
import types

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TARGETS = {
    "_sandbox_backend",
    "_process_has_ambient_caps",
    "_bwrap_launch_prefix",
    "_bwrap_usable",
    "_bwrap_argv",
    "_sandbox_infra_failure",
    "is_verification_infra_failure",
    "_exclude_sandbox_venv",
    "_python_requirement_files",
    "_worktree_state",
    "discard_verification_artifacts",
    "run_sandboxed_command",
    "prepare_environment",
    "_needs_spoke_core",
    "_spoke_core_ready",
    "_spoke_core_pythonpath",
    "_smoke_available",
    "_smoke_command",
    "_exclude_spoke_core_from_pytest",
    "verify_fix",
    "_test_failure_headline",
}

# Pulled from the source rather than restated here: a test that hard-codes the
# /etc allowlist or the timeout would keep passing after the real value drifted,
# which is exactly the regression these tests exist to catch.
CONSTANTS = {
    "SANDBOX_VENV_DIRNAME", "SANDBOX_TEST_TIMEOUT", "SANDBOX_INSTALL_TIMEOUT",
    "SANDBOX_TMP_BYTES", "SANDBOX_ETC_ALLOWLIST", "SANDBOX_ENV_PASSTHROUGH",
    "SANDBOX_UNAVAILABLE_RC", "SANDBOX_TIMEOUT_RC",
    "_SANDBOX_UNAVAILABLE_MARKER", "_SANDBOX_TIMEOUT_MARKER",
    "VERIFICATION_INFRA_PREFIX",
    "SPOKE_CORE_URL", "SPOKE_CORE_DIRNAME", "SPOKE_CORE_RETRIES", "_SPOKE_CORE_IMPORT_RE",
    "_CAP_CLEAR_ARGV",
    "SMOKE_HELPERS_DIRNAME", "SMOKE_LM_REF", "SMOKE_SCRIPT", "SMOKE_CI_FILE",
}


def _load():
    with open(os.path.join(HERE, "fix_engine.py")) as f:
        tree = ast.parse(f.read())
    def _is_const(node):
        return (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id in CONSTANTS)

    wanted = [n for n in tree.body
              if (isinstance(n, ast.FunctionDef) and n.name in TARGETS)
              or _is_const(n)]
    found_fns = {n.name for n in wanted if isinstance(n, ast.FunctionDef)}
    assert found_fns == TARGETS, f"missing: {TARGETS - found_fns}"
    found_consts = {n.targets[0].id for n in wanted if isinstance(n, ast.Assign)}
    assert found_consts == CONSTANTS, f"missing: {CONSTANTS - found_consts}"

    logger = types.SimpleNamespace(
        info=lambda *a, **k: None, error=lambda *a, **k: None,
        warning=lambda *a, **k: None, debug=lambda *a, **k: None)
    ns = {"os": os, "re": __import__("re"), "shutil": __import__("shutil"),
          "logger": logger}
    exec(compile(ast.Module(body=wanted, type_ignores=[]), "<fix_engine>", "exec"), ns)
    return ns


MOD = _load()


class FakeCompleted:
    def __init__(self, stdout="", stderr="", returncode=0):
        self.stdout, self.stderr, self.returncode = stdout, stderr, returncode


@pytest.fixture
def fake_subprocess(monkeypatch):
    """Replaces the `subprocess` module that the functions import locally."""
    calls = []

    def make(available, runner=None, bwrap_usable=True, probe_via_runner=False):
        mod = types.ModuleType("subprocess")
        mod.TimeoutExpired = __import__("subprocess").TimeoutExpired

        def run(argv, **kwargs):
            calls.append((argv, kwargs))
            name = argv[0]
            if argv[1:2] == ["--version"]:
                if name in available:
                    return FakeCompleted()
                raise FileNotFoundError(name)
            if (argv[0] == "bwrap" and argv[-1] == "/bin/true"
                    and not probe_via_runner):
                # _bwrap_usable's namespace probe. Answered here so that a test
                # supplying a `runner` for the real command does not have to
                # care about it; tests that exercise probe behaviour itself opt
                # in with probe_via_runner=True.
                return FakeCompleted(returncode=0 if bwrap_usable else 1)
            if runner:
                return runner(argv, kwargs)
            return FakeCompleted("out", "err", 0)

        mod.run = run
        monkeypatch.setitem(__import__("sys").modules, "subprocess", mod)
        return calls

    return make


# ── _sandbox_backend ────────────────────────────────────────────────────────

def test_bwrap_is_preferred_over_docker(fake_subprocess):
    fake_subprocess({"bwrap", "docker"})
    assert MOD["_sandbox_backend"]() == "bwrap"


def test_docker_used_when_bwrap_absent(fake_subprocess):
    fake_subprocess({"docker"})
    assert MOD["_sandbox_backend"]() == "docker"


def test_no_backend_returns_none(fake_subprocess):
    fake_subprocess(set())
    assert MOD["_sandbox_backend"]() is None


# ── _bwrap_argv ─────────────────────────────────────────────────────────────

def test_network_available_by_default_to_match_ci():
    """A verifier that disagrees with CI about a green commit is worse than none:
    lm's mDNS test asserts a non-loopback address, which --unshare-net removes."""
    argv = MOD["_bwrap_argv"]("/repo", "pytest")
    assert "--unshare-net" not in argv


def test_network_can_be_severed():
    argv = MOD["_bwrap_argv"]("/repo", "pytest", network=False)
    assert "--unshare-net" in argv


def test_resolver_bound_only_when_network_enabled():
    """/etc/resolv.conf is a symlink into systemd-resolved's runtime dir."""
    on = MOD["_bwrap_argv"]("/repo", "c", network=True)
    off = MOD["_bwrap_argv"]("/repo", "c", network=False)
    assert "/run/systemd/resolve" in on
    assert "/run/systemd/resolve" not in off


def test_tmpfs_is_explicitly_sized():
    """The tmpfs default is half of RAM; on a 1 GB host that is too small for
    repos that guard on free disk space."""
    argv = MOD["_bwrap_argv"]("/repo", "c")
    assert argv[argv.index("--tmpfs") - 2] == "--size"
    assert int(argv[argv.index("--tmpfs") - 1]) >= 2 * 1024 ** 3


def test_usr_is_read_only_and_repo_is_writable():
    argv = MOD["_bwrap_argv"]("/repo", "c")
    assert argv[argv.index("--ro-bind") + 1] == "/usr"
    i = argv.index("--bind")
    assert argv[i + 1] == "/repo" and argv[i + 2] == "/repo"


def test_usrmerge_dirs_are_symlinked_not_bound():
    argv = MOD["_bwrap_argv"]("/repo", "c")
    pairs = [(argv[i + 1], argv[i + 2])
             for i, a in enumerate(argv) if a == "--symlink"]
    assert ("usr/bin", "/bin") in pairs
    assert ("usr/lib", "/lib") in pairs
    assert ("usr/lib64", "/lib64") in pairs
    assert ("usr/sbin", "/sbin") in pairs


def test_all_namespaces_unshared():
    argv = MOD["_bwrap_argv"]("/repo", "c")
    for ns in ("user", "pid", "ipc", "uts", "cgroup"):
        assert f"--unshare-{ns}" in argv


def test_venv_bin_is_prepended_to_path():
    argv = MOD["_bwrap_argv"]("/repo", "c", venv_bin="/repo/.ab-venv/bin")
    path = argv[argv.index("PATH") + 1]
    assert path.startswith("/repo/.ab-venv/bin:")


def test_path_has_no_venv_when_absent():
    path = MOD["_bwrap_argv"]("/repo", "c")[
        MOD["_bwrap_argv"]("/repo", "c").index("PATH") + 1]
    assert ".ab-venv" not in path


def test_command_runs_under_shell_last():
    argv = MOD["_bwrap_argv"]("/repo", "pytest -q")
    assert argv[-3:] == ["/bin/sh", "-c", "pytest -q"]


def test_chdir_is_the_repo():
    argv = MOD["_bwrap_argv"]("/repo", "c")
    assert argv[argv.index("--chdir") + 1] == "/repo"


# ── run_sandboxed_command ───────────────────────────────────────────────────

def test_fails_closed_with_no_backend(fake_subprocess, tmp_path):
    fake_subprocess(set())
    res = MOD["run_sandboxed_command"]("rm -rf /", str(tmp_path))
    assert res.returncode == 127
    assert "No sandbox backend available" in res.stderr


def test_no_backend_never_executes_the_command(fake_subprocess, tmp_path):
    calls = fake_subprocess(set())
    MOD["run_sandboxed_command"]("touch /tmp/pwned", str(tmp_path))
    assert all(c[0][1:2] == ["--version"] for c in calls), \
        "command must never reach the host when unsandboxed"


def test_bwrap_backend_invokes_bwrap(fake_subprocess, tmp_path):
    calls = fake_subprocess({"bwrap"})
    res = MOD["run_sandboxed_command"]("pytest", str(tmp_path))
    argv = calls[-1][0]
    assert argv[0] == "bwrap" and argv[-1] == "pytest"
    assert res.returncode == 0


def test_bwrap_run_has_a_timeout(fake_subprocess, tmp_path):
    calls = fake_subprocess({"bwrap"})
    MOD["run_sandboxed_command"]("pytest", str(tmp_path))
    assert calls[-1][1].get("timeout") == 1800


def test_install_gets_a_longer_timeout_than_tests(tmp_path):
    """A cold multi-component venv downloads far more than a test run executes."""
    seen = []

    def runner(c, p, network=False, timeout=None):
        seen.append(timeout)
        return FakeCompleted("out", "", 0)

    ns = dict(MOD)
    ns["run_sandboxed_command"] = runner
    (tmp_path / "requirements.txt").write_text("")
    os.makedirs(tmp_path / ".git" / "info", exist_ok=True)
    types.FunctionType(MOD["prepare_environment"].__code__, ns,
                       "prepare_environment")(str(tmp_path))
    assert seen == [MOD["SANDBOX_INSTALL_TIMEOUT"]]
    assert MOD["SANDBOX_INSTALL_TIMEOUT"] >= MOD["SANDBOX_TEST_TIMEOUT"]


def test_existing_venv_is_placed_on_path(fake_subprocess, tmp_path):
    os.makedirs(tmp_path / ".ab-venv" / "bin")
    calls = fake_subprocess({"bwrap"})
    MOD["run_sandboxed_command"]("pytest", str(tmp_path))
    argv = calls[-1][0]
    assert argv[argv.index("PATH") + 1].startswith(
        str(tmp_path / ".ab-venv" / "bin") + ":")


def test_unreadable_cwd_is_an_error_not_a_host_run(fake_subprocess):
    fake_subprocess({"bwrap"})
    res = MOD["run_sandboxed_command"]("pytest", "/does/not/exist")
    assert res.returncode == 1


def test_sandbox_exception_is_captured(fake_subprocess, tmp_path):
    def boom(argv, kwargs):
        raise OSError("kaboom")
    fake_subprocess({"bwrap"}, runner=boom)
    res = MOD["run_sandboxed_command"]("pytest", str(tmp_path))
    assert res.returncode == 1 and "kaboom" in res.stderr


def test_docker_fallback_can_sever_network(fake_subprocess, tmp_path, monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    calls = fake_subprocess({"docker"})
    MOD["run_sandboxed_command"]("pytest", str(tmp_path), network=False)
    argv = calls[-1][0]
    assert argv[0] == "docker" and "none" in argv


def test_nonroot_docker_refuses_when_network_isolation_requested(fake_subprocess, tmp_path, monkeypatch):
    """The privileged helper has no network-isolation argument."""
    monkeypatch.setattr(os, "geteuid", lambda: 501, raising=False)
    calls = fake_subprocess({"docker"})
    result = MOD["run_sandboxed_command"]("pytest", str(tmp_path), network=False)
    assert MOD["_sandbox_infra_failure"](result)
    assert not any(argv[0] == "sudo" for argv, _ in calls)


# ── _sandbox_unavailable ────────────────────────────────────────────────────

def test_infra_failure_is_distinguished_from_test_failure():
    infra = FakeCompleted("", "No sandbox backend available (looked for ...)", 127)
    assert MOD["_sandbox_infra_failure"](infra) is True


def test_real_test_failure_is_not_infra():
    """A test suite exiting 127 on its own must not be excused as infra."""
    real = FakeCompleted("", "sh: pytest: command not found", 127)
    assert MOD["_sandbox_infra_failure"](real) is False


def test_passing_result_is_not_infra():
    assert MOD["_sandbox_infra_failure"](FakeCompleted("ok", "", 0)) is False


def test_sandbox_timeout_is_infra_not_a_test_failure():
    """A blown wall-clock budget is capacity, not a defect the model can fix."""
    t = FakeCompleted("", "Sandbox timed out after 1800s", 124)
    assert MOD["_sandbox_infra_failure"](t) is True


def test_a_suite_exiting_124_on_its_own_is_not_infra():
    assert MOD["_sandbox_infra_failure"](
        FakeCompleted("", "some test exited 124", 124)) is False


def test_timeout_is_reported_with_the_timeout_rc(fake_subprocess, tmp_path):
    import subprocess as real_sp

    def slow(argv, kwargs):
        raise real_sp.TimeoutExpired(argv, kwargs.get("timeout"))
    fake_subprocess({"bwrap"}, runner=slow)
    res = MOD["run_sandboxed_command"]("pytest", str(tmp_path))
    assert res.returncode == 124
    assert MOD["_sandbox_infra_failure"](res) is True


# ── _exclude_sandbox_venv ───────────────────────────────────────────────────

def test_venv_is_excluded_from_git():
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, ".git", "info"))
        MOD["_exclude_sandbox_venv"](d)
        with open(os.path.join(d, ".git", "info", "exclude")) as f:
            assert "/.ab-venv/" in f.read()


def test_exclude_is_idempotent():
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, ".git", "info"))
        for _ in range(3):
            MOD["_exclude_sandbox_venv"](d)
        with open(os.path.join(d, ".git", "info", "exclude")) as f:
            assert f.read().count("/.ab-venv/") == 1


def test_exclude_preserves_existing_entries():
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, ".git", "info"))
        p = os.path.join(d, ".git", "info", "exclude")
        with open(p, "w") as f:
            f.write("*.log\n")
        MOD["_exclude_sandbox_venv"](d)
        with open(p) as f:
            body = f.read()
        assert "*.log" in body and "/.ab-venv/" in body


def test_exclude_never_raises_on_a_bad_path():
    MOD["_exclude_sandbox_venv"]("/nonexistent/repo/path")


# ── prepare_environment ─────────────────────────────────────────────────────

def _invoke_prepare(tmp_path, files, results=None):
    """Runs prepare_environment with a stubbed runner.

    Returns (calls, return_value) where calls is a list of (cmd, network).
    `results` optionally supplies the FakeCompleted for each successive
    sandbox call, so a test can drive the install-failure branches."""
    for name in files:
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("")
    os.makedirs(tmp_path / ".git" / "info", exist_ok=True)
    seen = []
    queued = list(results or [])

    def runner(c, p, network=False, timeout=None):
        seen.append((c, network))
        return queued.pop(0) if queued else FakeCompleted("out", "", 0)

    ns = dict(MOD)
    ns["run_sandboxed_command"] = runner
    fn = types.FunctionType(MOD["prepare_environment"].__code__, ns,
                            "prepare_environment")
    return seen, fn(str(tmp_path))


def _capture_prepare(tmp_path, files):
    """Runs prepare_environment with a stubbed runner, returning (cmd, network)."""
    return _invoke_prepare(tmp_path, files)[0]


def test_install_phase_gets_network(tmp_path):
    seen = _capture_prepare(tmp_path, ["requirements.txt"])
    assert seen and seen[0][1] is True, "dependency install needs network"


def test_python_install_builds_a_venv(tmp_path):
    cmd = _capture_prepare(tmp_path, ["requirements.txt"])[0][0]
    assert "python3 -m venv .ab-venv" in cmd
    assert ".ab-venv/bin/python3 -m pip install --no-cache-dir -r requirements.txt" in cmd


def test_pip_steps_never_use_the_console_script(tmp_path):
    """A failed pip self-upgrade can leave bin/pip half-uninstalled
    ("Failed to restore .../bin/pip", rc 126 -- issue #1190); running pip as
    `python3 -m pip` keeps a broken console script from blocking the chain."""
    cmd = _capture_prepare(tmp_path, ["requirements.txt"])[0][0]
    assert ".ab-venv/bin/pip " not in cmd
    assert ".ab-venv/bin/python3 -m pip install --no-cache-dir --upgrade pip || true" in cmd


def test_every_pip_step_disables_the_cache(tmp_path):
    """The sandbox sets HOME=/tmp, a size-limited tmpfs; pip's download/build
    cache lands there and a cold install of a multi-component repo can fill
    it, failing the chain with "[Errno 28] No space left on device" (#1196).
    Every pip invocation must carry --no-cache-dir."""
    cmd = _capture_prepare(
        tmp_path, ["requirements.txt", "pyproject.toml"])[0][0]
    pip_steps = [s for s in cmd.split(" && ") if "pip install" in s]
    assert pip_steps, "expected pip install steps in the chain"
    for step in pip_steps:
        assert "--no-cache-dir" in step, f"pip step without --no-cache-dir: {step}"


def test_corrupted_venv_chain_is_rebuilt_once(tmp_path):
    """rc 126 means the venv's pip was found but not executable; the chain is
    retried once against a freshly rebuilt venv before giving up."""
    (tmp_path / ".ab-venv" / "bin").mkdir(parents=True)
    (tmp_path / ".ab-venv" / "bin" / "pip").write_text("#!/nonexistent\n")
    broken = FakeCompleted("", "sh: .ab-venv/bin/pip: Permission denied", 126)
    seen, out = _invoke_prepare(tmp_path, ["requirements.txt"],
                                results=[broken, FakeCompleted("ok", "", 0)])
    assert out is None
    assert len(seen) == 2 and seen[0][0] == seen[1][0]
    assert not (tmp_path / ".ab-venv").exists(), "the corrupted venv must be removed"


def test_venv_rebuild_failure_is_still_infra(tmp_path):
    _, out = _invoke_prepare(tmp_path, ["requirements.txt"],
                             results=[FakeCompleted("", "Permission denied", 126),
                                      FakeCompleted("", "Permission denied", 126)])
    assert MOD["is_verification_infra_failure"](out)
    assert "rc 126" in out


def test_pytest_is_always_installed(tmp_path):
    """verify_fix runs pytest; a repo that does not pin it must still verify."""
    cmd = _capture_prepare(tmp_path, ["pyproject.toml"])[0][0]
    assert "pip install --no-cache-dir pytest pytest-timeout" in cmd


def test_component_requirements_are_found_without_a_root_file(tmp_path):
    """lm has no root requirements.txt — only per-component ones."""
    cmd = _capture_prepare(
        tmp_path, ["agent/requirements.txt", "core/requirements-dev.txt"])[0][0]
    assert "agent/requirements.txt" in cmd
    assert "core/requirements-dev.txt" in cmd


def test_requirement_installs_are_non_fatal(tmp_path):
    """A transient index failure must not gate the merge (as in CI)."""
    cmd = _capture_prepare(tmp_path, ["requirements.txt"])[0][0]
    assert "pip install --no-cache-dir -r requirements.txt || true" in cmd


def test_pytest_install_is_fatal(tmp_path):
    """Unlike the repo's own deps, a missing test runner cannot be tolerated."""
    cmd = _capture_prepare(tmp_path, ["requirements.txt"])[0][0]
    assert not cmd.rstrip().endswith("|| true")


def test_venv_and_vendor_dirs_are_not_scanned(tmp_path):
    for d in (".ab-venv", "node_modules", "venv", "_lm"):
        p = tmp_path / d / "requirements.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("")
    assert MOD["_python_requirement_files"](str(tmp_path)) == []


def test_requirement_scan_is_sorted_and_relative(tmp_path):
    for name in ("z/requirements.txt", "a/requirements.txt"):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("")
    assert MOD["_python_requirement_files"](str(tmp_path)) == [
        "a/requirements.txt", "z/requirements.txt"]


def test_prepare_excludes_venv_from_git(tmp_path):
    _capture_prepare(tmp_path, ["requirements.txt"])
    with open(tmp_path / ".git" / "info" / "exclude") as f:
        assert "/.ab-venv/" in f.read()


def test_node_project_still_uses_npm(tmp_path):
    cmd, net = _capture_prepare(tmp_path, ["package.json"])[0]
    assert cmd == "npm install" and net is True


def test_unknown_project_installs_nothing(tmp_path):
    assert _capture_prepare(tmp_path, ["README.md"]) == []


# ── fleet smoke test (lm .github/scripts/smoke.sh) ──────────────────────────

def _smoke_repo(tmp_path, with_script=True):
    """A Python repo with a CI workflow; with_script simulates the helper clone."""
    for name in ("requirements.txt", ".github/workflows/ci.yml"):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("")
    os.makedirs(tmp_path / ".git" / "info", exist_ok=True)
    script = tmp_path / ".ab-smoke" / ".github" / "scripts" / "smoke.sh"
    if with_script:
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text("")
    return tmp_path


def _run_with(fn_name, results, *args):
    seen = []
    queued = list(results)

    def runner(c, p, network=True, timeout=None):
        seen.append((c, timeout))
        return queued.pop(0) if queued else FakeCompleted("out", "", 0)

    ns = dict(MOD)
    ns["run_sandboxed_command"] = runner
    fn = types.FunctionType(MOD[fn_name].__code__, ns, fn_name,
                            MOD[fn_name].__defaults__)
    return seen, fn(*args)


def test_prepare_fetches_smoke_helpers_then_runs_its_setup(tmp_path):
    repo = _smoke_repo(tmp_path)
    seen, out = _run_with("prepare_environment", [], str(repo))
    assert out is None
    cmds = [c for c, _ in seen]
    assert "sparse-checkout set .github" in cmds[0] and "-b dev" in cmds[0]
    assert "smoke.sh --no-fleet-rules --no-fetch --setup-only" in cmds[-1]
    assert seen[-1][1] == MOD["SANDBOX_INSTALL_TIMEOUT"]
    with open(repo / ".git" / "info" / "exclude") as f:
        assert "/.ab-smoke/" in f.read()


def test_failed_smoke_setup_is_infra_not_a_code_defect(tmp_path):
    repo = _smoke_repo(tmp_path)
    ok = FakeCompleted("", "", 0)
    _, out = _run_with("prepare_environment",
                       [ok, ok, FakeCompleted("", "pip failed", 1)], str(repo))
    assert MOD["is_verification_infra_failure"](out)


def test_verify_runs_the_smoke_test_first(tmp_path):
    repo = _smoke_repo(tmp_path)
    seen, out = _run_with("verify_fix", [FakeCompleted("SMOKE PASSED", "", 0)],
                          str(repo), "lbockenstedt/kvm", {})
    assert out == (True, None)
    assert len(seen) == 1 and "smoke.sh --no-fleet-rules --no-fetch" in seen[0][0]


def test_a_configured_per_repo_command_wins_over_the_smoke_test(tmp_path):
    repo = _smoke_repo(tmp_path)
    seen, out = _run_with("verify_fix", [FakeCompleted("ok", "", 0)], str(repo),
                          "lbockenstedt/kvm", {"repo_tests": {"lbockenstedt/kvm": "pytest -q tests"}})
    assert out == (True, None)
    assert [c for c, _ in seen] == ["pytest -q tests"]


@pytest.mark.parametrize("configured", [False, True])
def test_isolated_verification_disables_network(tmp_path, configured):
    """Both the fleet smoke test and configured test command must be isolated."""
    repo = _smoke_repo(tmp_path)
    seen = []

    def runner(command, path, network=True, timeout=None):
        seen.append(network)
        return FakeCompleted("ok", "", 0)

    ns = dict(MOD, run_sandboxed_command=runner)
    verify = types.FunctionType(MOD["verify_fix"].__code__, ns, "verify_fix")
    cfg = {"repo_tests": {"owner/repo": "pytest"}} if configured else {}
    assert verify(str(repo), "owner/repo", cfg, network=False) == (True, None)
    assert seen == [False]


def test_isolated_verification_rejects_external_qa(tmp_path):
    """External QA cannot prove the submitted code stayed off the network."""
    passed, reason = MOD["verify_fix"](str(tmp_path), "owner/repo",
                                       {"QA_API_URL": "https://example.invalid"}, network=False)
    assert not passed
    assert MOD["is_verification_infra_failure"](reason)


def test_isolated_verification_rejects_external_qa_repository(tmp_path, monkeypatch):
    """An environment-configured QA repository is also an external path."""
    monkeypatch.setenv("QA_REPO", "owner/qa")
    passed, reason = MOD["verify_fix"](str(tmp_path), "owner/repo", {}, network=False)
    assert not passed
    assert MOD["is_verification_infra_failure"](reason)


def test_a_failed_per_repo_run_names_its_failures_on_the_logged_line(tmp_path, monkeypatch):
    """The log scanner reads only the ERROR line, so the failures must be on it (ab#540)."""
    repo = _smoke_repo(tmp_path)
    logged = []
    monkeypatch.setattr(MOD["logger"], "error", lambda m, *a, **k: logged.append(m))
    output = ("." * 72 + " [ 50%]\n" + "F" * 3 + " [100%]\n"
              "=========== short test summary info ===========\n"
              "FAILED tests/test_a.py::test_one - AssertionError: boom\n"
              "FAILED tests/test_a.py::test_two - KeyError: 'x'\n"
              "======= 2 failed, 210 passed in 9.10s =======\n"
              "failing components: core\n")
    _, (ok, _msg) = _run_with("verify_fix", [FakeCompleted(output, "", 1)], str(repo),
                              "lbockenstedt/kvm", {"repo_tests": {"lbockenstedt/kvm": "pytest -q tests"}})
    first_line = logged[-1].splitlines()[0]
    assert not ok
    assert "tests/test_a.py::test_one" in first_line and "tests/test_a.py::test_two" in first_line
    assert "2 failed, 210 passed" in first_line and "failing components: core" in first_line


def test_a_failed_smoke_run_names_its_failures_on_the_logged_line(tmp_path, monkeypatch):
    repo = _smoke_repo(tmp_path)
    logged = []
    monkeypatch.setattr(MOD["logger"], "error", lambda m, *a, **k: logged.append(m))
    output = ("." * 72 + "\nFAILED tests/test_b.py::test_three - ValueError\n"
              "1 failed, 9 passed in 0.50s\nSMOKE FAILED at: tests\n")
    _, (ok, _msg) = _run_with("verify_fix", [FakeCompleted(output, "", 1)],
                              str(repo), "lbockenstedt/kvm", {})
    assert not ok and "tests/test_b.py::test_three" in logged[-1].splitlines()[0]


def test_smoke_failure_is_fed_back_as_a_test_failure(tmp_path):
    repo = _smoke_repo(tmp_path)
    _, (ok, msg) = _run_with("verify_fix", [FakeCompleted("1 failed\nSMOKE FAILED at: tests", "", 1)],
                             str(repo), "lbockenstedt/kvm", {})
    assert not ok and "SMOKE FAILED" in msg
    assert not MOD["is_verification_infra_failure"](msg)


def test_smoke_setup_problem_is_infra(tmp_path):
    repo = _smoke_repo(tmp_path)
    _, (ok, msg) = _run_with("verify_fix", [FakeCompleted("no python3 found", "", 2)],
                             str(repo), "lbockenstedt/kvm", {})
    assert not ok and MOD["is_verification_infra_failure"](msg)


def test_without_the_smoke_script_verify_uses_the_detected_command(tmp_path):
    repo = _smoke_repo(tmp_path, with_script=False)
    seen, _ = _run_with("verify_fix", [], str(repo), "lbockenstedt/kvm", {})
    assert [c for c, _ in seen] == ["python3 -m pytest"]


# ── discard_verification_artifacts ──────────────────────────────────────────

import subprocess as _sp


def _git_repo(tmp_path):
    _sp.run(["git", "init", "-q", str(tmp_path)], check=True)
    _sp.run(["git", "-C", str(tmp_path), "config", "user.email", "t@t"], check=True)
    _sp.run(["git", "-C", str(tmp_path), "config", "user.name", "t"], check=True)
    (tmp_path / "src.py").write_text("original\n")
    (tmp_path / "cache.json").write_text("{}\n")
    _sp.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    _sp.run(["git", "-C", str(tmp_path), "commit", "-qm", "init"], check=True)
    return tmp_path


def test_test_artifacts_are_reverted(tmp_path):
    """lm's agent tests rewrite pxmx_agent_cache.json during the run."""
    r = _git_repo(tmp_path)
    before = MOD["_worktree_state"](str(r))
    (r / "cache.json").write_text("touched by tests\n")
    MOD["discard_verification_artifacts"](str(r), before)
    assert (r / "cache.json").read_text() == "{}\n"


def test_the_fix_itself_is_never_reverted(tmp_path):
    """Only paths clean BEFORE verification may be reverted."""
    r = _git_repo(tmp_path)
    (r / "src.py").write_text("the fix\n")
    before = MOD["_worktree_state"](str(r))
    (r / "cache.json").write_text("artifact\n")
    MOD["discard_verification_artifacts"](str(r), before)
    assert (r / "src.py").read_text() == "the fix\n"
    assert (r / "cache.json").read_text() == "{}\n"


def test_untracked_artifacts_are_removed(tmp_path):
    r = _git_repo(tmp_path)
    before = MOD["_worktree_state"](str(r))
    (r / "__pycache__").mkdir()
    (r / "__pycache__" / "x.pyc").write_text("x")
    (r / "stray.log").write_text("x")
    MOD["discard_verification_artifacts"](str(r), before)
    assert not (r / "__pycache__").exists()
    assert not (r / "stray.log").exists()


def test_new_untracked_files_from_the_fix_survive(tmp_path):
    """A fix that ADDS a file must keep it."""
    r = _git_repo(tmp_path)
    (r / "new_module.py").write_text("added by the fix\n")
    before = MOD["_worktree_state"](str(r))
    MOD["discard_verification_artifacts"](str(r), before)
    assert (r / "new_module.py").exists()


def test_unreadable_state_is_a_no_op(tmp_path):
    r = _git_repo(tmp_path)
    (r / "cache.json").write_text("changed\n")
    MOD["discard_verification_artifacts"](str(r), None)
    assert (r / "cache.json").read_text() == "changed\n"


def test_worktree_state_on_a_non_repo_is_none(tmp_path):
    assert MOD["_worktree_state"](str(tmp_path / "nope")) is None


# ── Secret containment ──────────────────────────────────────────────────────
# The sandbox runs UNTRUSTED repository code with the network on. A read-only
# mount stops writes, not reads, so isolation here has to mean "the secret is
# not present", not "the secret is not writable".

def test_clearenv_is_set(tmp_path):
    """Without --clearenv the jail inherits GITHUB_TOKEN and the LLM keys."""
    argv = MOD["_bwrap_argv"](str(tmp_path), "pytest")
    assert "--clearenv" in argv


def test_clearenv_precedes_every_setenv(tmp_path):
    """bwrap applies options in argv order, so a --clearenv after a --setenv
    would wipe the value it was meant to keep."""
    argv = MOD["_bwrap_argv"](str(tmp_path), "pytest")
    first_setenv = argv.index("--setenv")
    assert argv.index("--clearenv") < first_setenv


def test_service_environment_does_not_reach_the_sandbox(monkeypatch, tmp_path):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_supersecret")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-supersecret")
    argv = MOD["_bwrap_argv"](str(tmp_path), "pytest")
    joined = " ".join(argv)
    assert "ghp_supersecret" not in joined
    assert "sk-supersecret" not in joined
    assert "GITHUB_TOKEN" not in argv


def test_etc_is_not_bound_wholesale(tmp_path):
    """/etc holds /etc/ab/config.json (GITHUB_TOKEN + hub secrets), /etc/shadow
    and /etc/ssh; binding all of it hands them to repository code."""
    argv = MOD["_bwrap_argv"](str(tmp_path), "pytest")
    pairs = list(zip(argv, argv[1:]))
    assert ("--ro-bind", "/etc") not in pairs
    assert ("--ro-bind-try", "/etc") not in pairs
    assert ("--bind", "/etc") not in pairs


def test_ab_config_is_never_exposed(tmp_path):
    """/etc/ab/config.json is the single highest-value secret on the host."""
    assert not any(e == "ab" or e.startswith("ab/")
                   for e in MOD["SANDBOX_ETC_ALLOWLIST"])
    argv = MOD["_bwrap_argv"](str(tmp_path), "pytest")
    assert not any(a.startswith("/etc/ab") for a in argv)


def test_host_credential_files_are_not_allowlisted(tmp_path):
    forbidden = {"shadow", "gshadow", "ssh", "sudoers", "sudoers.d",
                 "ab", "systemd", "cron.d"}
    assert not (set(MOD["SANDBOX_ETC_ALLOWLIST"]) & forbidden)


def test_etc_allowlist_keeps_name_and_tls_resolution(tmp_path):
    """Dropping these would break DNS or TLS inside the jail, which looks like
    a failing test suite rather than a sandbox misconfiguration."""
    allow = set(MOD["SANDBOX_ETC_ALLOWLIST"])
    for needed in ("passwd", "group", "nsswitch.conf", "hosts",
                   "resolv.conf", "ssl", "ca-certificates.conf"):
        assert needed in allow, needed


def test_allowlisted_etc_entries_use_ro_bind_try(tmp_path):
    """An entry absent on a given host must not abort the whole jail."""
    argv = MOD["_bwrap_argv"](str(tmp_path), "pytest")
    for i, arg in enumerate(argv):
        if arg.startswith("/etc/") and argv[i - 1] not in ("--ro-bind-try",):
            assert argv[i - 2] == "--ro-bind-try", arg


# ── Unusable bubblewrap ─────────────────────────────────────────────────────

def test_installed_but_unusable_bwrap_falls_back_to_docker(fake_subprocess):
    """bwrap --version succeeding proves only that the binary exists; a host
    with user namespaces disabled must not select it."""
    fake_subprocess({"bwrap", "docker"}, bwrap_usable=False)
    assert MOD["_sandbox_backend"]() == "docker"


def test_unusable_bwrap_with_no_docker_is_no_backend(fake_subprocess):
    fake_subprocess({"bwrap"}, bwrap_usable=False)
    assert MOD["_sandbox_backend"]() is None


def test_bwrap_usable_probe_actually_starts_a_jail(fake_subprocess):
    calls = fake_subprocess({"bwrap"})
    MOD["_bwrap_usable"]()
    argv = calls[-1][0]
    assert argv[0] == "bwrap" and "--unshare-user" in argv


def _symlinks(argv):
    return {(argv[i + 1], argv[i + 2]) for i, a in enumerate(argv) if a == "--symlink"}


def test_probe_builds_the_same_rootfs_as_the_real_jail(fake_subprocess, tmp_path):
    """The probe must not be able to fail for a reason the real jail would not.

    Omitting the /lib and /lib64 usr-merge symlinks leaves no dynamic loader,
    so /bin/true dies with "execvp: No such file or directory" -- bwrap exits
    non-zero even though the namespaces were created perfectly. That reads as
    "this host has no user namespaces", disables the sandbox, and fails every
    verification closed on a host where the sandbox actually works."""
    calls = fake_subprocess({"bwrap"})
    MOD["_bwrap_usable"]()
    probe = calls[-1][0]
    real = MOD["_bwrap_argv"](str(tmp_path), "pytest")
    missing = _symlinks(real) - _symlinks(probe)
    assert not missing, f"probe omits rootfs symlinks the real jail has: {missing}"


def test_probe_provides_a_dynamic_loader(fake_subprocess):
    calls = fake_subprocess({"bwrap"})
    MOD["_bwrap_usable"]()
    probe = calls[-1][0]
    assert ("usr/lib", "/lib") in _symlinks(probe)
    assert ("usr/lib64", "/lib64") in _symlinks(probe)


def test_bwrap_startup_failure_is_infra_not_a_test_failure(fake_subprocess, tmp_path):
    """bwrap exits non-zero with a `bwrap:` diagnostic when it cannot build the
    jail; as a plain rc that is indistinguishable from a failing suite and
    would be fed to the model as a code defect it can never fix."""
    def runner(argv, kwargs):
        return FakeCompleted("", "bwrap: No permissions to creating new namespace", 1)

    fake_subprocess({"bwrap"}, runner=runner)
    res = MOD["run_sandboxed_command"]("pytest", str(tmp_path))
    assert res.returncode == MOD["SANDBOX_UNAVAILABLE_RC"]
    assert MOD["_sandbox_infra_failure"](res)


def test_real_test_failure_is_not_mistaken_for_a_bwrap_startup_failure(
        fake_subprocess, tmp_path):
    def runner(argv, kwargs):
        return FakeCompleted("1 failed, 2 passed", "bwrap: whatever", 1)

    fake_subprocess({"bwrap"}, runner=runner)
    res = MOD["run_sandboxed_command"]("pytest", str(tmp_path))
    assert res.returncode == 1
    assert not MOD["_sandbox_infra_failure"](res)


# ── Docker parity ───────────────────────────────────────────────────────────

def test_docker_timeout_is_infra_like_the_bwrap_path(fake_subprocess, tmp_path, monkeypatch):
    """The Docker fallback used to swallow TimeoutExpired in its generic
    handler and return rc 1, so verify_fix reported a timeout as a failing
    test -- the exact conflation the bwrap path was fixed to avoid."""
    real_timeout = __import__("subprocess").TimeoutExpired

    def runner(argv, kwargs):
        raise real_timeout(cmd=argv, timeout=1800)

    fake_subprocess({"docker"}, runner=runner)
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    res = MOD["run_sandboxed_command"]("pytest", str(tmp_path))
    assert res.returncode == MOD["SANDBOX_TIMEOUT_RC"]
    assert MOD["_sandbox_infra_failure"](res)


# ── Infra-failure signalling (return value, never an exception) ─────────────

def test_infra_predicate_matches_the_prefix():
    msg = MOD["VERIFICATION_INFRA_PREFIX"] + " no backend"
    assert MOD["is_verification_infra_failure"](msg)


def test_infra_predicate_rejects_ordinary_test_output():
    assert not MOD["is_verification_infra_failure"]("2 failed, 5 passed")
    assert not MOD["is_verification_infra_failure"](None)
    assert not MOD["is_verification_infra_failure"]("")


def test_prepare_reports_infra_failure_without_raising(tmp_path):
    """Raising would land in each caller's broad `except Exception`, which
    records a generic code error -- a REPLAYABLE failure kind that comes back
    later as 'a verified finding about the CODE'."""
    unavailable = FakeCompleted(
        "", MOD["_SANDBOX_UNAVAILABLE_MARKER"] + " ...", MOD["SANDBOX_UNAVAILABLE_RC"])
    _, out = _invoke_prepare(tmp_path, ["requirements.txt"], results=[unavailable])
    assert MOD["is_verification_infra_failure"](out)


def test_failed_venv_or_pytest_install_is_infra(tmp_path):
    """The chain is &&-joined and ends with the pytest install, so a non-zero
    rc means there is no test runner; letting it through yields a
    'pytest: not found' failure reported to the model as a code defect.
    (Two results: the chain is retried once on a fresh venv first.)"""
    fail = FakeCompleted("", "no module venv", 1)
    _, out = _invoke_prepare(tmp_path, ["requirements.txt"], results=[fail, fail])
    assert MOD["is_verification_infra_failure"](out)


def test_optional_bootstrap_failure_is_not_fatal(tmp_path):
    """Many fleet repos have a Makefile with no `install` target (make exits
    2); that was tolerated before and must stay tolerated."""
    _, out = _invoke_prepare(tmp_path, ["Makefile"],
                             results=[FakeCompleted("", "No rule to make target", 2)])
    assert out is None


def test_optional_bootstrap_still_reports_a_broken_sandbox(tmp_path):
    unavailable = FakeCompleted(
        "", MOD["_SANDBOX_UNAVAILABLE_MARKER"] + " ...", MOD["SANDBOX_UNAVAILABLE_RC"])
    _, out = _invoke_prepare(tmp_path, ["Makefile"], results=[unavailable])
    assert MOD["is_verification_infra_failure"](out)


def test_successful_prepare_returns_none(tmp_path):
    _, out = _invoke_prepare(tmp_path, ["requirements.txt"])
    assert out is None


def test_repo_with_no_dependency_file_returns_none(tmp_path):
    _, out = _invoke_prepare(tmp_path, ["README.md"])
    assert out is None


# ── Worktree parsing ────────────────────────────────────────────────────────

def _state_from(records, tmp_path, monkeypatch):
    mod = types.ModuleType("subprocess")
    mod.run = lambda argv, **kw: FakeCompleted("\0".join(records), "", 0)
    monkeypatch.setitem(__import__("sys").modules, "subprocess", mod)
    return MOD["_worktree_state"](str(tmp_path))


def test_worktree_state_handles_paths_with_spaces(tmp_path, monkeypatch):
    """Default porcelain QUOTES such a path; -z never does, so a quoted name
    would make discard_verification_artifacts miss the artifact entirely."""
    state = _state_from(["?? my notes.txt", ""], tmp_path, monkeypatch)
    assert state == {"my notes.txt": "??"}


def test_worktree_state_handles_renames(tmp_path, monkeypatch):
    """A rename emits TWO -z records; consuming only the first would treat the
    old path as a separate untracked entry and delete it."""
    state = _state_from(["R  new.py", "old.py", " M other.py", ""],
                        tmp_path, monkeypatch)
    assert state == {"new.py": "R ", "other.py": " M"}


def test_worktree_state_uses_z(tmp_path, monkeypatch):
    seen = {}
    mod = types.ModuleType("subprocess")

    def run(argv, **kw):
        seen["argv"] = argv
        return FakeCompleted("", "", 0)

    mod.run = run
    monkeypatch.setitem(__import__("sys").modules, "subprocess", mod)
    MOD["_worktree_state"](str(tmp_path))
    assert "-z" in seen["argv"]


# ── LM spoke BaseSpoke dependency ───────────────────────────────────────────
# Ten of the sixteen fleet repos import BaseSpoke from the lm repo. A
# standalone clone fails at COLLECTION with "No module named 'core'", which is
# not a defect in the diff -- so verification would reject fixes CI would pass.

def _spoke(tmp_path, body="from core.src.base_spoke import BaseSpoke\n"):
    (tmp_path / "src").mkdir(parents=True, exist_ok=True)
    (tmp_path / "src" / "dns_spoke.py").write_text(body)
    return str(tmp_path)


def _usable_lm(tmp_path):
    """A _lm directory a real clone would leave behind: a git repo with the
    module the spokes import."""
    core = tmp_path / MOD["SPOKE_CORE_DIRNAME"]
    (core / ".git").mkdir(parents=True, exist_ok=True)
    (core / "core" / "src").mkdir(parents=True, exist_ok=True)
    (core / "core" / "src" / "base_spoke.py").write_text("class BaseSpoke: pass\n")
    return core


def test_spoke_importing_base_spoke_needs_core(tmp_path):
    assert MOD["_needs_spoke_core"](_spoke(tmp_path)) is True


def test_bare_base_spoke_import_is_detected(tmp_path):
    assert MOD["_needs_spoke_core"](_spoke(tmp_path, "from base_spoke import BaseSpoke\n"))


def test_repo_that_owns_base_spoke_does_not_need_a_checkout(tmp_path):
    """lm itself contains core/src/base_spoke.py; cloning lm into lm would be
    both wrong and recursive."""
    p = _spoke(tmp_path)
    (tmp_path / "core" / "src").mkdir(parents=True)
    (tmp_path / "core" / "src" / "base_spoke.py").write_text("class BaseSpoke: pass\n")
    assert MOD["_needs_spoke_core"](p) is False


def test_already_provisioned_repo_is_not_recloned(tmp_path):
    p = _spoke(tmp_path)
    _usable_lm(tmp_path)
    assert MOD["_needs_spoke_core"](p) is False


def test_partial_lm_checkout_counts_as_missing(tmp_path):
    """A clone killed mid-flight (timeout, OOM) leaves a bare _lm directory;
    trusting it by name alone would skip provisioning and fail every test
    module at import -- a phantom code defect (#1200 family)."""
    p = _spoke(tmp_path)
    (tmp_path / MOD["SPOKE_CORE_DIRNAME"]).mkdir()
    assert MOD["_needs_spoke_core"](p) is True
    assert MOD["_spoke_core_ready"](p) is False


def test_lm_without_the_module_counts_as_missing(tmp_path):
    """A _lm that is a git repo but has no BaseSpoke module (layout drift,
    interrupted sparse-checkout) is not a usable checkout either."""
    p = _spoke(tmp_path)
    core = tmp_path / MOD["SPOKE_CORE_DIRNAME"]
    (core / ".git").mkdir(parents=True)
    assert MOD["_needs_spoke_core"](p) is True


def test_standalone_repo_does_not_need_core(tmp_path):
    (tmp_path / "app.py").write_text("import os\n")
    assert MOD["_needs_spoke_core"](str(tmp_path)) is False


def _prepare_with_runner(tmp_path, runner):
    """Runs prepare_environment with an arbitrary stubbed runner."""
    os.makedirs(tmp_path / ".git" / "info", exist_ok=True)
    ns = dict(MOD, run_sandboxed_command=runner)
    fn = types.FunctionType(MOD["prepare_environment"].__code__, ns,
                            "prepare_environment")
    return fn(str(tmp_path))


def test_prepare_checks_out_lm_core_for_a_spoke(tmp_path):
    _spoke(tmp_path)
    seen = []

    def runner(c, p, network=True, timeout=None):
        seen.append((c, network))
        # A real clone leaves the checkout behind; materialize it so the
        # readiness gate sees a provisioned repo.
        _usable_lm(tmp_path)
        return FakeCompleted("", "", 0)

    out = _prepare_with_runner(tmp_path, runner)
    assert out is None
    assert MOD["SPOKE_CORE_URL"] in seen[0][0]
    assert "sparse-checkout set core .github" in seen[0][0]
    assert seen[0][1] is True, "the checkout needs network"
    assert seen[0][0].startswith(f"rm -rf {MOD['SPOKE_CORE_DIRNAME']}"), (
        "a stale partial checkout must be cleared before cloning")


def test_failed_core_checkout_is_infra_not_a_code_defect(tmp_path):
    _spoke(tmp_path)
    _, out = _invoke_prepare(
        tmp_path, ["requirements.txt"],
        results=[FakeCompleted("", "could not resolve host", 128)]
        * MOD["SPOKE_CORE_RETRIES"])
    assert MOD["is_verification_infra_failure"](out)


def test_transient_checkout_failure_is_retried(tmp_path):
    """A single transient network fault must not kill an otherwise good fix:
    the checkout is retried until it succeeds or the budget runs out (#1200)."""
    _spoke(tmp_path)
    seen = []

    def runner(c, p, network=True, timeout=None):
        seen.append(c)
        if len(seen) < MOD["SPOKE_CORE_RETRIES"]:
            return FakeCompleted("", "Connection was reset by peer", 128)
        _usable_lm(tmp_path)
        return FakeCompleted("", "", 0)

    out = _prepare_with_runner(tmp_path, runner)
    assert out is None
    assert len(seen) == MOD["SPOKE_CORE_RETRIES"]


def test_persistent_checkout_failure_exhausts_the_retry_budget(tmp_path):
    _spoke(tmp_path)
    seen = []

    def runner(c, p, network=True, timeout=None):
        seen.append(c)
        return FakeCompleted("", "could not resolve host", 254)

    out = _prepare_with_runner(tmp_path, runner)
    assert MOD["is_verification_infra_failure"](out)
    assert "could not check out the lm core dependency" in out
    assert len(seen) == MOD["SPOKE_CORE_RETRIES"] + 1, (
        "the budget is bounded (retries + 1 fallback); it must not retry forever")


def test_rc_zero_without_the_module_is_not_a_provisioned_checkout(tmp_path):
    """A clone that exits 0 but leaves no BaseSpoke module must not be trusted:
    every test module would fail at import -- a phantom code defect."""
    _spoke(tmp_path)
    _, out = _invoke_prepare(tmp_path, ["requirements.txt"])
    assert MOD["is_verification_infra_failure"](out)


def test_non_spoke_repo_skips_the_checkout(tmp_path):
    seen, out = _invoke_prepare(tmp_path, ["requirements.txt"])
    assert out is None
    assert not any(MOD["SPOKE_CORE_URL"] in c for c, _ in seen)


def test_core_checkout_is_on_pythonpath(tmp_path):
    """Checking lm out is useless unless the test run can import it; its CI
    sets PYTHONPATH to _lm and _lm/core/src."""
    (tmp_path / MOD["SPOKE_CORE_DIRNAME"]).mkdir()
    pp = MOD["_spoke_core_pythonpath"](str(tmp_path))
    argv = MOD["_bwrap_argv"](str(tmp_path), "pytest", pythonpath=pp)
    i = argv.index("PYTHONPATH")
    assert argv[i - 1] == "--setenv"
    assert argv[i + 1] == pp
    assert pp.split(":") == [str(tmp_path / "_lm"),
                             str(tmp_path / "_lm" / "core" / "src")]


def test_pythonpath_is_wired_through_the_real_entry_point(fake_subprocess, tmp_path):
    os.makedirs(tmp_path / MOD["SPOKE_CORE_DIRNAME"])
    calls = fake_subprocess({"bwrap"})
    MOD["run_sandboxed_command"]("pytest", str(tmp_path))
    argv = calls[-1][0]
    assert "PYTHONPATH" in argv, "run_sandboxed_command must pass the core path on"


def test_no_pythonpath_when_there_is_no_core_checkout(fake_subprocess, tmp_path):
    calls = fake_subprocess({"bwrap"})
    MOD["run_sandboxed_command"]("pytest", str(tmp_path))
    assert "PYTHONPATH" not in calls[-1][0]


def test_core_checkout_is_excluded_from_commits(tmp_path):
    """The fixer stages with `git add -A`; a whole lm checkout riding into the
    PR would bury the fix."""
    os.makedirs(tmp_path / ".git" / "info")
    MOD["_exclude_sandbox_venv"](str(tmp_path))
    body = (tmp_path / ".git" / "info" / "exclude").read_text().split()
    assert "/%s/" % MOD["SPOKE_CORE_DIRNAME"] in body
    assert "/%s/" % MOD["SANDBOX_VENV_DIRNAME"] in body


def test_core_checkout_requirements_are_not_installed(tmp_path):
    """_lm is a dependency checkout, not part of the repo under test."""
    (tmp_path / MOD["SPOKE_CORE_DIRNAME"]).mkdir()
    (tmp_path / MOD["SPOKE_CORE_DIRNAME"] / "requirements.txt").write_text("")
    (tmp_path / "requirements.txt").write_text("")
    assert MOD["_python_requirement_files"](str(tmp_path)) == ["requirements.txt"]


# ── Probe caching ───────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _reset_bwrap_cache():
    """The proven-usable flag is module state; isolate it between tests."""
    MOD["_BWRAP_USABLE"] = False
    yield
    MOD["_BWRAP_USABLE"] = False


def _probe_calls(calls):
    return [c for c, _ in calls if c and c[0] == "bwrap" and c[-1] == "/bin/true"]


def test_probe_runs_once_not_on_every_sandbox_call(fake_subprocess, tmp_path):
    """run_sandboxed_command selects a backend every time; re-probing on each
    call is wasted work and a fresh chance to fail transiently."""
    calls = fake_subprocess({"bwrap"})
    for _ in range(4):
        MOD["run_sandboxed_command"]("pytest", str(tmp_path))
    assert len(_probe_calls(calls)) == 1


def test_a_transient_probe_failure_does_not_stick(fake_subprocess, tmp_path):
    """A timeout on a loaded 1 vCPU host must not permanently disable the
    sandbox: the next call has to be able to recover."""
    state = {"usable": False}

    def runner(argv, kwargs):
        if argv[0] == "bwrap" and argv[-1] == "/bin/true":
            return FakeCompleted(returncode=0 if state["usable"] else 1)
        return FakeCompleted("out", "", 0)

    fake_subprocess({"bwrap"}, runner=runner, probe_via_runner=True)
    assert MOD["_sandbox_backend"]() is None
    state["usable"] = True
    assert MOD["_sandbox_backend"]() == "bwrap"


def test_probe_timeout_is_not_a_permanent_verdict(fake_subprocess, tmp_path):
    real_timeout = __import__("subprocess").TimeoutExpired
    state = {"slow": True}

    def runner(argv, kwargs):
        if argv[0] == "bwrap" and argv[-1] == "/bin/true":
            if state["slow"]:
                raise real_timeout(cmd=argv, timeout=120)
            return FakeCompleted(returncode=0)
        return FakeCompleted("out", "", 0)

    fake_subprocess({"bwrap"}, runner=runner, probe_via_runner=True)
    assert MOD["_sandbox_backend"]() is None
    state["slow"] = False
    assert MOD["_sandbox_backend"]() == "bwrap"


# ---------------------------------------------------------------- ambient caps
#
# bwrap is not setuid, and a non-setuid bwrap refuses to start when the calling
# process holds ANY capability ("Unexpected capabilities but not setuid").
# AppBuilder's unit grants AmbientCapabilities=CAP_NET_BIND_SERVICE so it can
# bind :443 as an unprivileged user, so every bwrap the SERVICE launched failed
# while the same command run by hand succeeded -- the discrepancy that made this
# look first like missing user namespaces and then like probe timeouts.

_STATUS_WITH_CAP = "Name:\tpython3\nUid:\t999\t999\t999\t999\nCapAmb:\t0000000000000400\n"
_STATUS_NO_CAP = "Name:\tpython3\nUid:\t999\t999\t999\t999\nCapAmb:\t0000000000000000\n"


@pytest.fixture
def fake_proc_status(monkeypatch):
    """Serve a chosen /proc/self/status; other opens are untouched."""
    import builtins
    real_open = builtins.open

    def _install(text):
        def fake_open(path, *a, **k):
            if path == "/proc/self/status":
                if text is None:
                    raise FileNotFoundError(path)
                import io
                return io.StringIO(text)
            return real_open(path, *a, **k)
        monkeypatch.setattr(builtins, "open", fake_open)
    return _install


def test_ambient_caps_are_detected(fake_proc_status):
    fake_proc_status(_STATUS_WITH_CAP)
    assert MOD["_process_has_ambient_caps"]() is True


def test_no_ambient_caps_is_detected(fake_proc_status):
    fake_proc_status(_STATUS_NO_CAP)
    assert MOD["_process_has_ambient_caps"]() is False


def test_missing_proc_status_is_not_an_error(fake_proc_status):
    """A non-Linux dev box has no /proc/self/status. That must read as "no
    ambient capabilities", never raise -- this runs on the sandbox hot path."""
    fake_proc_status(None)
    assert MOD["_process_has_ambient_caps"]() is False


def test_unparseable_cap_line_is_not_an_error(fake_proc_status):
    fake_proc_status("CapAmb:\tnot-a-number\n")
    assert MOD["_process_has_ambient_caps"]() is False


def test_no_prefix_when_the_process_holds_no_capabilities(fake_proc_status):
    """A host that grants no ambient capability must pay nothing: no extra
    process in the chain, no dependency on setpriv."""
    fake_proc_status(_STATUS_NO_CAP)
    assert MOD["_bwrap_launch_prefix"]() == []


def test_prefix_clears_ambient_caps_when_they_are_held(fake_proc_status, monkeypatch):
    fake_proc_status(_STATUS_WITH_CAP)
    monkeypatch.setattr(MOD["shutil"], "which", lambda n: "/usr/bin/" + n)
    assert MOD["_bwrap_launch_prefix"]() == ["setpriv", "--ambient-caps=-all"]


def test_missing_setpriv_does_not_crash_the_sandbox(fake_proc_status, monkeypatch):
    """Without setpriv the jail cannot start, but that must surface as bwrap's
    own diagnostic plus an actionable warning -- not a NoneType/TypeError from
    argv construction."""
    fake_proc_status(_STATUS_WITH_CAP)
    monkeypatch.setattr(MOD["shutil"], "which", lambda n: None)
    assert MOD["_bwrap_launch_prefix"]() == []


def test_the_real_jail_drops_ambient_caps(fake_proc_status, monkeypatch, tmp_path):
    fake_proc_status(_STATUS_WITH_CAP)
    monkeypatch.setattr(MOD["shutil"], "which", lambda n: "/usr/bin/" + n)
    argv = MOD["_bwrap_argv"](str(tmp_path), "pytest")
    assert argv[:2] == ["setpriv", "--ambient-caps=-all"]
    assert argv[2] == "bwrap", "bwrap must still be the command setpriv execs"


def test_the_probe_drops_ambient_caps_too(fake_proc_status, monkeypatch, fake_subprocess):
    """A probe that runs under different capabilities than the real jail proves
    nothing: it would pass while every real run failed, or vice versa."""
    fake_proc_status(_STATUS_WITH_CAP)
    monkeypatch.setattr(MOD["shutil"], "which", lambda n: "/usr/bin/" + n)
    calls = fake_subprocess({"bwrap", "setpriv"})
    MOD["_bwrap_usable"]()
    probe = calls[-1][0]
    assert probe[:2] == ["setpriv", "--ambient-caps=-all"]
    assert "bwrap" in probe


def test_probe_and_jail_use_the_identical_prefix(fake_proc_status, monkeypatch,
                                                 fake_subprocess, tmp_path):
    """Pinned structurally rather than by restating the prefix, so the two can
    never drift apart."""
    fake_proc_status(_STATUS_WITH_CAP)
    monkeypatch.setattr(MOD["shutil"], "which", lambda n: "/usr/bin/" + n)
    calls = fake_subprocess({"bwrap", "setpriv"})
    MOD["_bwrap_usable"]()
    probe = calls[-1][0]
    real = MOD["_bwrap_argv"](str(tmp_path), "pytest")
    n = len(MOD["_CAP_CLEAR_ARGV"])
    assert probe[:n] == real[:n] == list(MOD["_CAP_CLEAR_ARGV"])


def test_clearenv_still_applies_under_the_cap_prefix(fake_proc_status, monkeypatch, tmp_path):
    """The secret-containment guarantees must survive the argv change: --clearenv
    still has to precede every --setenv, and it is now no longer argv[1]."""
    fake_proc_status(_STATUS_WITH_CAP)
    monkeypatch.setattr(MOD["shutil"], "which", lambda n: "/usr/bin/" + n)
    argv = MOD["_bwrap_argv"](str(tmp_path), "pytest")
    assert "--clearenv" in argv
    assert argv.index("--clearenv") < min(
        i for i, a in enumerate(argv) if a == "--setenv")
    assert not any(a.startswith("/etc/ab") for a in argv)
