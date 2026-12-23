"""Tests for the strict publication lookup and create-response verification in github_ops.

Every test uses controlled fakes (no network, no GitHub API). Invalid inputs must raise
PublicationLookupError before any call on the repository object or property of a PR."""
from types import SimpleNamespace

import pytest
import requests
from github import GithubException

import main  # noqa: F401 - loads github_ops in import order (a direct import is circular)
import github_ops
from github_ops import (
    PublicationLookupError,
    find_exact_open_pull_request,
    verify_publication_pull_request,
)

HEAD_SHA = "a" * 40
OTHER_SHA = "b" * 40
SHA64 = "c" * 64

# Expected identity used by every test unless a test overrides one field.
EXPECTED = dict(
    head_repo="Owner/Fork",
    head_ref="feat",
    base_repo="Owner/Main",
    base_ref="main",
    commit_sha=HEAD_SHA,
)


def make_pr(head_repo="owner/fork", head_ref="feat", sha=HEAD_SHA,
            base_repo="owner/main", base_ref="main", state="open"):
    """Builds a fake PR with the identity fields the helper reads. None means a missing repo."""
    head_repo_obj = None if head_repo is None else SimpleNamespace(full_name=head_repo)
    base_repo_obj = None if base_repo is None else SimpleNamespace(full_name=base_repo)
    return SimpleNamespace(
        head=SimpleNamespace(repo=head_repo_obj, ref=head_ref, sha=sha),
        base=SimpleNamespace(repo=base_repo_obj, ref=base_ref),
        state=state,
    )


class FakeRepo:
    """Fake repository whose get_pulls records its calls and returns a canned iterable.
    full_name defaults to the expected base repo; pass another value to model a wrong repo."""

    def __init__(self, items=(), raises=None, full_name="Owner/Main"):
        self.items = list(items)
        self.raises = raises
        self.full_name = full_name
        self.calls = []

    def get_pulls(self, **kwargs):
        """Records the call; raises if configured, else returns the canned items."""
        self.calls.append(kwargs)
        if self.raises is not None:
            raise self.raises
        return iter(self.items)


def failing_after(pr, error):
    """Yields one candidate, then raises error on the next lazy step."""
    yield pr
    raise error


class ExplodingPR:
    """A PR-like object whose attribute access fails the test, to prove no property is read."""

    def __getattr__(self, name):
        raise AssertionError(f"PR property {name!r} was read before validation")


# ---- find_exact_open_pull_request: valid results ----

def test_exact_match_returns_pr_and_queries_head_owner_and_base():
    pr = make_pr()
    repo = FakeRepo([pr])
    assert find_exact_open_pull_request(repo, **EXPECTED) is pr
    assert repo.calls == [{"state": "open", "head": "Owner:feat", "base": "main"}]


def test_verified_zero_returns_none():
    repo = FakeRepo([])
    assert find_exact_open_pull_request(repo, **EXPECTED) is None
    assert len(repo.calls) == 1


def test_repo_names_are_case_folded_but_refs_and_sha_are_not():
    # Repo names differ only by case: still a match.
    pr = make_pr(head_repo="OWNER/FORK", base_repo="owner/MAIN")
    assert find_exact_open_pull_request(FakeRepo([pr]), **EXPECTED) is pr


# ---- find_exact_open_pull_request: mismatched or missing identity ----

MISMATCH_CASES = [
    ("head repository", dict(head_repo="other/fork")),
    ("head ref", dict(head_ref="feat2")),
    ("head commit SHA", dict(sha=OTHER_SHA)),
    ("base repository", dict(base_repo="other/main")),
    ("base ref", dict(base_ref="develop")),
]


@pytest.mark.parametrize("label, override", MISMATCH_CASES)
def test_lookup_rejects_candidate_mismatching_any_field(label, override):
    with pytest.raises(PublicationLookupError, match=label):
        find_exact_open_pull_request(FakeRepo([make_pr(**override)]), **EXPECTED)


@pytest.mark.parametrize("override", [dict(head_repo=None), dict(base_repo=None)])
def test_lookup_rejects_candidate_with_missing_repo(override):
    with pytest.raises(PublicationLookupError, match="missing"):
        find_exact_open_pull_request(FakeRepo([make_pr(**override)]), **EXPECTED)


def test_lookup_rejects_malformed_identity_value():
    with pytest.raises(PublicationLookupError, match="malformed"):
        find_exact_open_pull_request(FakeRepo([make_pr(sha=None)]), **EXPECTED)


def test_lookup_rejects_wrong_sha_including_case_difference():
    # The SHA is compared exactly, so an uppercase copy of the right digits is a mismatch.
    with pytest.raises(PublicationLookupError, match="head commit SHA"):
        find_exact_open_pull_request(FakeRepo([make_pr(sha=HEAD_SHA.upper())]), **EXPECTED)


def test_lookup_rejects_ref_differing_only_by_case():
    with pytest.raises(PublicationLookupError, match="head ref"):
        find_exact_open_pull_request(FakeRepo([make_pr(head_ref="Feat")]), **EXPECTED)


def test_lookup_rejects_unexpected_candidate_even_when_alone():
    # A single candidate that does not match is not absence and not success.
    with pytest.raises(PublicationLookupError):
        find_exact_open_pull_request(FakeRepo([make_pr(base_ref="develop")]), **EXPECTED)


# ---- find_exact_open_pull_request: multiple candidates and failures ----

def test_multiple_matching_candidates_raise():
    repo = FakeRepo([make_pr(), make_pr()])
    with pytest.raises(PublicationLookupError, match="multiple"):
        find_exact_open_pull_request(repo, **EXPECTED)


def test_multiple_candidates_with_one_mismatch_raise():
    repo = FakeRepo([make_pr(), make_pr(base_ref="develop")])
    with pytest.raises(PublicationLookupError):
        find_exact_open_pull_request(repo, **EXPECTED)


def test_get_pulls_error_raises_chained_and_does_not_return_none():
    original = GithubException(500, {"message": "boom"}, None)
    with pytest.raises(PublicationLookupError) as info:
        find_exact_open_pull_request(FakeRepo(raises=original), **EXPECTED)
    assert info.value.__cause__ is original


def test_get_pulls_connection_error_raises():
    original = requests.ConnectionError("down")
    with pytest.raises(PublicationLookupError) as info:
        find_exact_open_pull_request(FakeRepo(raises=original), **EXPECTED)
    assert info.value.__cause__ is original


def test_iteration_error_after_candidate_is_not_confirmed():
    original = GithubException(502, {"message": "gateway"}, None)

    class LazyRepo:
        """Repo whose lazy iterator yields one matching PR and then fails."""

        full_name = "Owner/Main"

        def get_pulls(self, **kwargs):
            return failing_after(make_pr(), original)

    with pytest.raises(PublicationLookupError) as info:
        find_exact_open_pull_request(LazyRepo(), **EXPECTED)
    assert info.value.__cause__ is original


def test_iteration_error_with_no_candidate_is_not_absence():
    original = GithubException(500, {"message": "boom"}, None)

    class LazyRepo:
        """Repo whose lazy iterator fails before yielding anything."""

        full_name = "Owner/Main"

        def get_pulls(self, **kwargs):
            return _raise_immediately(original)

    with pytest.raises(PublicationLookupError) as info:
        find_exact_open_pull_request(LazyRepo(), **EXPECTED)
    assert info.value.__cause__ is original


def _raise_immediately(error):
    """Generator that raises before yielding, to model a failed first page."""
    raise error
    yield  # pragma: no cover - makes this a generator


def test_error_text_does_not_leak_remote_response():
    secret = "ghp_SECRETVALUE"
    with pytest.raises(PublicationLookupError) as info:
        find_exact_open_pull_request(
            FakeRepo(raises=GithubException(500, {"message": secret}, None)), **EXPECTED)
    assert secret not in str(info.value)


# ---- invalid inputs: explicit error and no API call ----

INVALID_INPUTS = [
    dict(commit_sha="a" * 39),
    dict(commit_sha="a" * 41),
    dict(commit_sha=HEAD_SHA.upper()),
    dict(commit_sha="g" * 40),
    dict(commit_sha="c" * 63),
    dict(commit_sha=None),
    dict(head_ref=""),
    dict(head_ref=" feat"),
    dict(head_ref="feat branch"),
    dict(head_ref="a:b"),
    dict(head_ref=None),
    dict(base_ref=""),
    dict(base_ref=None),
    dict(head_repo="ownerfork"),
    dict(head_repo="a/b/c"),
    dict(head_repo="owner/ fork"),
    dict(head_repo=""),
    dict(head_repo=None),
    dict(base_repo="owner"),
    dict(base_repo=None),
]


@pytest.mark.parametrize("override", INVALID_INPUTS)
def test_invalid_lookup_input_raises_before_any_api_call(override):
    repo = FakeRepo([make_pr()])
    with pytest.raises(PublicationLookupError):
        find_exact_open_pull_request(repo, **{**EXPECTED, **override})
    assert repo.calls == []


def test_missing_get_pulls_raises_without_call():
    with pytest.raises(PublicationLookupError):
        find_exact_open_pull_request(object(), **EXPECTED)


def test_none_repo_object_raises():
    with pytest.raises(PublicationLookupError):
        find_exact_open_pull_request(None, **EXPECTED)


# ---- verify_publication_pull_request: create-response verification ----

def test_verify_returns_pr_on_complete_match():
    pr = make_pr()
    assert verify_publication_pull_request(pr, **EXPECTED) is pr


def test_verify_none_create_response_raises():
    with pytest.raises(PublicationLookupError, match="no pull request"):
        verify_publication_pull_request(None, **EXPECTED)


@pytest.mark.parametrize("label, override", MISMATCH_CASES)
def test_verify_rejects_mismatch_in_any_field(label, override):
    with pytest.raises(PublicationLookupError, match=label):
        verify_publication_pull_request(make_pr(**override), **EXPECTED)


@pytest.mark.parametrize("override", [dict(head_repo=None), dict(base_repo=None)])
def test_verify_rejects_missing_identity(override):
    with pytest.raises(PublicationLookupError, match="missing"):
        verify_publication_pull_request(make_pr(**override), **EXPECTED)


def test_verify_accepts_repo_case_difference_only():
    pr = make_pr(head_repo="OWNER/fork", base_repo="Owner/MAIN")
    assert verify_publication_pull_request(pr, **EXPECTED) is pr


@pytest.mark.parametrize("override", INVALID_INPUTS)
def test_verify_validates_inputs_before_reading_pr(override):
    # ExplodingPR fails the test on any property read, so validation must come first.
    with pytest.raises(PublicationLookupError):
        verify_publication_pull_request(ExplodingPR(), **{**EXPECTED, **override})


def test_verify_and_lookup_share_one_validator():
    # Both entry points must reject the same malformed input through the same validator.
    with pytest.raises(PublicationLookupError):
        verify_publication_pull_request(make_pr(), **{**EXPECTED, "commit_sha": SHA64.upper()})
    with pytest.raises(PublicationLookupError):
        find_exact_open_pull_request(FakeRepo([]), **{**EXPECTED, "commit_sha": SHA64.upper()})


def test_sha64_is_accepted_as_exact_identity():
    pr = make_pr(sha=SHA64)
    assert verify_publication_pull_request(pr, **{**EXPECTED, "commit_sha": SHA64}) is pr


# ---- target repository identity: wrong or missing repo means no query ----

class NoNameRepo:
    """Repo-like object with get_pulls but no full_name attribute at all."""

    def __init__(self):
        self.calls = []

    def get_pulls(self, **kwargs):
        """Records the call; must never be reached when the repo identity is unproven."""
        self.calls.append(kwargs)
        return iter([])


class RaisingNameRepo(NoNameRepo):
    """Repo whose full_name property raises an ordinary error when read."""

    @property
    def full_name(self):
        """Simulates a lazy repo property that fails on read."""
        raise TimeoutError("lazy repo read timed out")


@pytest.mark.parametrize("full_name", ["Other/Main", "owner/other", "owner/main/extra", "notarepo", "", None, 7])
def test_wrong_or_malformed_target_repo_raises_without_query(full_name):
    repo = FakeRepo([], full_name=full_name)
    with pytest.raises(PublicationLookupError):
        find_exact_open_pull_request(repo, **EXPECTED)
    assert repo.calls == []


def test_wrong_target_repo_with_empty_query_is_not_verified_absence():
    # A successful empty query against the wrong repo must never return None.
    repo = FakeRepo([], full_name="someone/else")
    with pytest.raises(PublicationLookupError, match="not the requested base repository"):
        find_exact_open_pull_request(repo, **EXPECTED)
    assert repo.calls == []


def test_missing_target_repo_name_raises_without_query():
    repo = NoNameRepo()
    with pytest.raises(PublicationLookupError, match="no full_name"):
        find_exact_open_pull_request(repo, **EXPECTED)
    assert repo.calls == []


def test_raising_target_repo_name_is_sanitized_chained_and_not_queried():
    repo = RaisingNameRepo()
    with pytest.raises(PublicationLookupError) as info:
        find_exact_open_pull_request(repo, **EXPECTED)
    assert isinstance(info.value.__cause__, TimeoutError)
    assert "lazy repo read timed out" not in str(info.value)
    assert repo.calls == []


def test_target_repo_name_matches_case_insensitively():
    pr = make_pr()
    repo = FakeRepo([pr], full_name="OWNER/main")
    assert find_exact_open_pull_request(repo, **EXPECTED) is pr


def test_invalid_input_still_fails_before_target_repo_is_read():
    # Input validation runs first, so a malformed argument never reaches repo_obj.full_name.
    repo = FakeRepo([])
    with pytest.raises(PublicationLookupError):
        find_exact_open_pull_request(repo, **{**EXPECTED, "commit_sha": "a" * 39})
    assert repo.calls == []


# ---- PR state: must be exactly 'open' ----

STATE_CASES = [
    ("closed", dict(state="closed")),
    ("OPEN", dict(state="OPEN")),
    ("merged", dict(state="merged")),
    ("None", dict(state=None)),
    ("integer", dict(state=3)),
]


@pytest.mark.parametrize("label, override", STATE_CASES)
def test_lookup_rejects_candidate_with_non_open_state(label, override):
    with pytest.raises(PublicationLookupError):
        find_exact_open_pull_request(FakeRepo([make_pr(**override)]), **EXPECTED)


def test_lookup_rejects_candidate_missing_state():
    pr = make_pr()
    del pr.state
    with pytest.raises(PublicationLookupError, match="missing"):
        find_exact_open_pull_request(FakeRepo([pr]), **EXPECTED)


@pytest.mark.parametrize("label, override", STATE_CASES)
def test_verify_rejects_create_response_with_non_open_state(label, override):
    with pytest.raises(PublicationLookupError):
        verify_publication_pull_request(make_pr(**override), **EXPECTED)


def test_verify_rejects_create_response_missing_state():
    pr = make_pr()
    del pr.state
    with pytest.raises(PublicationLookupError, match="missing"):
        verify_publication_pull_request(pr, **EXPECTED)


# ---- arbitrary ordinary exceptions: sanitized, chained, never swallowed ----

@pytest.mark.parametrize("error", [TimeoutError("slow"), ValueError("bad json"), RuntimeError("x")])
def test_arbitrary_query_error_is_wrapped_and_chained(error):
    with pytest.raises(PublicationLookupError) as info:
        find_exact_open_pull_request(FakeRepo(raises=error), **EXPECTED)
    assert info.value.__cause__ is error


def test_arbitrary_iteration_error_after_candidate_is_not_confirmed():
    error = ValueError("json decode failed")

    class LazyRepo(FakeRepo):
        """Yields one matching PR, then raises a JSON-style error on the next page."""

        def get_pulls(self, **kwargs):
            """Returns a generator that fails after the first candidate."""
            self.calls.append(kwargs)
            return failing_after(make_pr(), error)

    with pytest.raises(PublicationLookupError) as info:
        find_exact_open_pull_request(LazyRepo(), **EXPECTED)
    assert info.value.__cause__ is error


def test_arbitrary_iteration_error_before_any_candidate_is_not_absence():
    error = TimeoutError("first page timed out")

    class LazyRepo(FakeRepo):
        """Fails on the first lazy step, before yielding anything."""

        def get_pulls(self, **kwargs):
            """Returns a generator that raises before the first candidate."""
            self.calls.append(kwargs)
            return _raise_immediately(error)

    with pytest.raises(PublicationLookupError) as info:
        find_exact_open_pull_request(LazyRepo(), **EXPECTED)
    assert info.value.__cause__ is error


def test_query_error_message_is_sanitized():
    secret = "ghp_ANOTHERSECRET"
    with pytest.raises(PublicationLookupError) as info:
        find_exact_open_pull_request(FakeRepo(raises=RuntimeError(secret)), **EXPECTED)
    assert secret not in str(info.value)


def test_base_exception_is_not_caught():
    # Only ordinary exceptions are wrapped; interrupts must propagate unchanged.
    with pytest.raises(KeyboardInterrupt):
        find_exact_open_pull_request(FakeRepo(raises=KeyboardInterrupt()), **EXPECTED)


class RaisingHeadPR:
    """PR whose head property raises an ordinary error on lazy read."""

    state = "open"

    @property
    def head(self):
        """Simulates a lazy PR property that fails on read."""
        raise ConnectionError("lazy head fetch failed")

    base = SimpleNamespace(repo=SimpleNamespace(full_name="owner/main"), ref="main")


class RaisingStatePR:
    """PR whose state property raises an ordinary error on lazy read."""

    @property
    def state(self):
        """Simulates a lazy state read that fails."""
        raise TimeoutError("state read timed out")

    head = make_pr().head
    base = make_pr().base


@pytest.mark.parametrize("pr_factory", [RaisingHeadPR, RaisingStatePR])
def test_lookup_wraps_lazy_identity_or_state_read_errors(pr_factory):
    with pytest.raises(PublicationLookupError) as info:
        find_exact_open_pull_request(FakeRepo([pr_factory()]), **EXPECTED)
    assert info.value.__cause__ is not None


@pytest.mark.parametrize("pr_factory", [RaisingHeadPR, RaisingStatePR])
def test_verify_wraps_lazy_identity_or_state_read_errors(pr_factory):
    with pytest.raises(PublicationLookupError) as info:
        verify_publication_pull_request(pr_factory(), **EXPECTED)
    assert info.value.__cause__ is not None
