"""Sandboxed read-only repository tools for agentic fix generation."""
# Standard modules for glob matching, JSON, paths and regex search.
import fnmatch
import json
import os
import re
# Type hints for the tool interfaces.
from typing import Any, Callable, Dict, Iterable, List, Optional


# Read-only tool definitions (OpenAI function-calling format) offered to the model.
REPO_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "grep",
            "description": "Search repository text files with a Python regular expression. Returns matching path, line number, and line text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Python regular expression to search for."},
                    "path_glob": {"type": "string", "description": "Optional repo-relative glob such as 'src/**/*.py'."},
                    "max_results": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a repo-relative text file, optionally constrained to 1-based inclusive line numbers.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Repo-relative file path."},
                    "start_line": {"type": "integer", "minimum": 1},
                    "end_line": {"type": "integer", "minimum": 1},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List one repo-relative directory without recursing.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Repo-relative directory path; omit or use '.' for the repository root."},
                },
                "required": [],
            },
        },
    },
]


#: Directories that are never part of the source tree even when the checkout is
#: not a git repository: VCS metadata, caches, dependencies and build output.
#: Hidden directories (``.tox``, ``.eggs``, ``.mypy_cache``, custom venv names,
#: ...) are pruned separately by their leading dot, and a git checkout defers to
#: ``git ls-files`` (which honors .gitignore) instead of this list entirely.
_NON_SOURCE_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules",
                    ".tox", ".eggs", ".mypy_cache", ".pytest_cache", ".ruff_cache",
                    "build", "dist", "site-packages"}


# Extra system-prompt text explaining the tools and the required final JSON answer.
_AGENTIC_FIX_INSTRUCTIONS = (
    "You have read-only repository tools (grep, read_file, list_dir) scoped to the "
    "target checkout. Use them when the shown context is incomplete, the target file "
    "is uncertain, or you need an exact search anchor. Tool results are read-only; "
    "do not ask for writes. Your final answer must still be ONLY the requested JSON "
    "object with confidence and targeted {file, search, replace} edits for existing files. "
    "You may also add an optional \"fixes\" object mapping the path of a NEW file to its "
    "complete content; never create a file with an empty search. Copy search "
    "snippets from actual file content, not from line numbers, metadata, or markers."
)


class RepoToolExecutor:
    """Runs the read-only repo tools inside one checkout, refusing paths that escape it."""
    def __init__(self, repo_checkout_path: str, *, max_output_chars: int = 12000,
                 max_file_chars: int = 60000, max_grep_results: int = 80):
        """Remember the checkout root and the output limits (each with a sane minimum)."""
        self.root = os.path.realpath(repo_checkout_path)
        self.max_output_chars = max(1000, int(max_output_chars or 12000))
        self.max_file_chars = max(1000, int(max_file_chars or 60000))
        self.max_grep_results = max(1, int(max_grep_results or 80))

    def _resolve(self, path: Optional[str]) -> str:
        """Make a repo-relative path absolute, rejecting anything outside the checkout."""
        # An empty path means the repo root; absolute paths are refused outright.
        rel = "." if path in (None, "") else str(path)
        if os.path.isabs(rel):
            raise ValueError("absolute paths are not allowed")
        # Resolve symlinks and "..", then make sure the result is still inside the root.
        target = os.path.realpath(os.path.join(self.root, rel))
        if os.path.commonpath([self.root, target]) != self.root:
            raise ValueError("path escapes repository checkout")
        return target

    def _relpath(self, path: str) -> str:
        """Return the path relative to the checkout, always with forward slashes."""
        return os.path.relpath(path, self.root).replace(os.sep, "/")

    def _bounded_json(self, data: Dict[str, Any]) -> str:
        """Encode a tool result as JSON, cutting it down to the output limit if needed."""
        # Small enough: return as-is.
        text = json.dumps(data, ensure_ascii=False)
        if len(text) <= self.max_output_chars:
            return text
        # Too big: flag it, cut the content field, and hard-cut the JSON text as a last resort.
        data = dict(data)
        data["truncated"] = True
        data["content"] = str(data.get("content", ""))[: self.max_output_chars]
        text = json.dumps(data, ensure_ascii=False)
        return text[: self.max_output_chars] + "…"

    def list_dir(self, path: str = ".") -> str:
        """List one directory (first 200 entries), marking each as file or dir."""
        # The path must be a directory inside the checkout.
        target = self._resolve(path)
        if not os.path.isdir(target):
            raise ValueError("path is not a directory")
        # Collect names in sorted order, capped at 200.
        entries = []
        for name in sorted(os.listdir(target))[:200]:
            full = os.path.join(target, name)
            entries.append({"name": name, "type": "dir" if os.path.isdir(full) else "file"})
        return self._bounded_json({"path": self._relpath(target), "entries": entries})

    def read_file(self, path: str, start_line: Optional[int] = None, end_line: Optional[int] = None) -> str:
        """Read a file, whole (up to the size limit) or a 1-based inclusive line range."""
        # Check the path and that the line range makes sense.
        target = self._resolve(path)
        if not os.path.isfile(target):
            raise ValueError("path is not a file")
        if start_line is not None and int(start_line) < 1:
            raise ValueError("start_line must be >= 1")
        if end_line is not None and int(end_line) < 1:
            raise ValueError("end_line must be >= 1")
        if start_line is not None and end_line is not None and int(end_line) < int(start_line):
            raise ValueError("end_line must be >= start_line")
        # No range: read up to the size limit and note if it was cut.
        with open(target, "r", encoding="utf-8", errors="replace") as f:
            if start_line is None and end_line is None:
                content = f.read(self.max_file_chars + 1)
                truncated = len(content) > self.max_file_chars
                content = content[: self.max_file_chars]
                start, end = 1, content.count("\n") + 1
            # Range given: default to 200 lines from the start line.
            else:
                start = int(start_line or 1)
                end = int(end_line or (start + 199))
                lines = []
                # Keep only lines inside the range.
                for idx, line in enumerate(f, start=1):
                    if idx < start:
                        continue
                    if idx > end:
                        break
                    lines.append(line)
                content = "".join(lines)
                truncated = False
        # Return the content with the range actually read.
        return self._bounded_json({
            "path": self._relpath(target),
            "start_line": start,
            "end_line": end,
            "content": content,
            "truncated": truncated,
        })

    def _git_candidate_relpaths(self) -> Optional[List[str]]:
        """Repo-relative paths worth searching, or None when git cannot answer.

        ``git ls-files`` makes the repository's own ignore rules (.gitignore,
        .git/info/exclude, the global ignore file) decide what is scanned, so
        custom venv names, build output and other ignored trees never reach the
        search. Untracked files inside hidden directories are dropped too;
        git-tracked files under hidden dirs (``.github/``) are kept. Returns
        None when the checkout is not a usable git repository or git fails, so
        the caller can fall back to a pruned os.walk.
        """
        import subprocess

        def _ls_files(flags):
            out = subprocess.run(
                ["git", "-C", self.root, "ls-files", "-z"] + flags,
                capture_output=True, timeout=30, check=True,
            ).stdout
            return [p for p in out.decode("utf-8", "replace").split("\0") if p]

        try:
            tracked = _ls_files(["--cached"])
            others = _ls_files(["--others", "--exclude-standard"])
        except Exception:  # noqa: BLE001 - no git binary, timeout, or not a repo
            return None
        # Drop untracked files under hidden directories (.tox, .eggs,
        # .mypy_cache, scratch venvs); tracked files there are real source.
        visible = [f for f in others
                   if not any(part.startswith(".") for part in f.split("/")[:-1])]
        return sorted(set(tracked) | set(visible))

    def _iter_candidate_files(self, path_glob: Optional[str]) -> Iterable[str]:
        """Yield checkout files whose relative path matches the glob (all by default).

        Git checkouts are enumerated through ``git ls-files`` so .gitignore
        decides what is searched; anything else falls back to a pruned os.walk.
        """
        # The glob must not be absolute or climb out with "..".
        glob_pat = (path_glob or "**/*").replace(os.sep, "/")
        if os.path.isabs(glob_pat) or ".." in glob_pat.split("/"):
            raise ValueError("path_glob must stay inside the repository")
        # Git checkout: ignore rules come from git itself, not a hardcoded list.
        candidates = self._git_candidate_relpaths()
        if candidates is not None:
            for rel in candidates:
                # Match the relative path, with or without a leading slash.
                if fnmatch.fnmatch(rel, glob_pat) or fnmatch.fnmatch("/" + rel, glob_pat):
                    yield os.path.join(self.root, rel)
            return
        # Non-git fallback: walk the tree, pruning VCS, cache, dependency, build
        # and hidden folders in place so os.walk never descends into them.
        for base, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs
                       if d not in _NON_SOURCE_DIRS and not d.startswith(".")]
            # Match the relative path, with or without a leading slash.
            for name in files:
                full = os.path.join(base, name)
                rel = self._relpath(full)
                if fnmatch.fnmatch(rel, glob_pat) or fnmatch.fnmatch("/" + rel, glob_pat):
                    yield full

    def grep(self, pattern: str, path_glob: Optional[str] = None, max_results: Optional[int] = None) -> str:
        """Search file lines with a regex; return matches up to a result limit."""
        # The pattern is required and must compile.
        if not pattern:
            raise ValueError("pattern is required")
        try:
            rx = re.compile(pattern)
        except re.error as e:
            raise ValueError(f"invalid regex: {e}") from e
        # Cap the result count at both the request and our own limit.
        limit = min(max(1, int(max_results or 50)), self.max_grep_results)
        matches: List[Dict[str, Any]] = []
        scanned = 0
        # Scan every candidate file line by line.
        for full in self._iter_candidate_files(path_glob):
            scanned += 1
            try:
                with open(full, "r", encoding="utf-8", errors="replace") as f:
                    for line_no, line in enumerate(f, start=1):
                        # Record each match (text cut to 500 chars); stop at the limit.
                        if rx.search(line):
                            matches.append({
                                "path": self._relpath(full),
                                "line": line_no,
                                "text": line.rstrip("\n")[:500],
                            })
                            if len(matches) >= limit:
                                return self._bounded_json({"matches": matches, "truncated": True, "files_scanned": scanned})
            # Unreadable files are skipped.
            except OSError:
                continue
        return self._bounded_json({"matches": matches, "truncated": False, "files_scanned": scanned})

    def execute(self, name: str, args: Dict[str, Any]) -> str:
        """Run the named tool; errors are returned to the model as JSON, not raised."""
        # Dispatch to the matching tool.
        try:
            if name == "grep":
                return self.grep(args.get("pattern"), args.get("path_glob"), args.get("max_results"))
            if name == "read_file":
                return self.read_file(args.get("path"), args.get("start_line"), args.get("end_line"))
            if name == "list_dir":
                return self.list_dir(args.get("path", "."))
            raise ValueError(f"unknown repo tool: {name}")
        # Report the error to the model so it can correct itself.
        except Exception as e:  # noqa: BLE001 - tool errors are returned to the model
            return self._bounded_json({"error": str(e), "tool": name})


def _tool_name_and_args(tool_call: Dict[str, Any]) -> tuple[str, Dict[str, Any]]:
    """Pull the tool name and arguments from a tool call, in either of its two shapes."""
    # The name may be under "function" or at the top level.
    fn = tool_call.get("function") or {}
    name = fn.get("name") or tool_call.get("name") or ""
    raw_args = fn.get("arguments") or tool_call.get("arguments") or {}
    # Arguments may be a JSON string or already a dict; anything else becomes empty.
    if isinstance(raw_args, str):
        try:
            args = json.loads(raw_args or "{}")
        except json.JSONDecodeError:
            args = {}
    elif isinstance(raw_args, dict):
        args = raw_args
    else:
        args = {}
    return name, args


def _augment_messages(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Copy the messages and add the tool instructions to the system prompt."""
    # Append to the existing system message if there is one ...
    out = [dict(m) for m in messages]
    for msg in out:
        if msg.get("role") == "system":
            msg["content"] = (msg.get("content") or "") + "\n\n" + _AGENTIC_FIX_INSTRUCTIONS
            return out
    # ... otherwise add a new one at the front.
    return [{"role": "system", "content": _AGENTIC_FIX_INSTRUCTIONS}] + out


def _result_text(result: Any) -> str:
    """Return the text of an LLM result, whether a dict or a plain value."""
    if isinstance(result, dict):
        return result.get("text") or ""
    return str(result or "")


# Sent when the model replies in prose instead of a tool call or the JSON answer.
_PROSE_NUDGE = ("Your last reply contained neither a tool call nor the JSON edits object. "
                "If you still need to inspect the repo, call a tool. Otherwise return ONLY "
                "the final JSON edits object now (optionally with a \"fixes\" map for new files) — no prose.")


def run_agentic_fix(call_llm_fn: Callable[[List[Dict[str, Any]], Optional[List[Dict[str, Any]]]], Any],
                     messages: List[Dict[str, Any]], repo_checkout_path: str, *, max_iterations: int = 8,
                     max_result_chars: int = 12000, logger: Any = None) -> str:
    """Run a bounded read-only tool loop and return the model's final text."""
    # Set up the executor, the conversation with tool instructions, and the step limit.
    executor = RepoToolExecutor(repo_checkout_path, max_output_chars=max_result_chars)
    loop_messages = _augment_messages(messages)
    max_iterations = max(1, int(max_iterations or 8))

    # A reply with no tool calls AND no JSON object is the model narrating
    # mid-investigation ("Now let me check the serializer…"), not its answer.
    # Returning it as final burned two of cs#184's three fix attempts as
    # "no JSON". Ask for the edits object instead — bounded, so a model that
    # only ever replies in prose still terminates.
    prose_nudges_left = 2
    # Each step: ask the model and handle its reply.
    for _ in range(max_iterations):
        result = call_llm_fn(loop_messages, REPO_TOOLS)
        # A plain (non-dict) reply is final.
        if not isinstance(result, dict):
            return str(result or "")
        tool_calls = result.get("tool_calls") or []
        text = result.get("text") or ""
        # No tool calls: accept JSON or nudge a prose-only reply.
        if not tool_calls:
            if "{" in text:
                return text
            if prose_nudges_left <= 0:
                break
            prose_nudges_left -= 1
            if logger:
                logger.info("agentic fix loop: reply had no tool call and no JSON object; "
                            "asking for the final edits object")
            loop_messages.append({"role": "assistant", "content": text})
            loop_messages.append({"role": "user", "content": _PROSE_NUDGE})
            continue
        # Record the assistant's tool calls, then run each one and add its result.
        loop_messages.append({"role": "assistant", "content": text, "tool_calls": tool_calls})
        for tc in tool_calls:
            name, args = _tool_name_and_args(tc)
            content = executor.execute(name, args)
            # Cut long results to the limit.
            if len(content) > max_result_chars:
                content = content[:max_result_chars] + "…"
            loop_messages.append({
                "role": "tool",
                "tool_call_id": tc.get("id") or name or "repo_tool",
                "name": name or "repo_tool",
                "content": content,
            })

    # Out of steps: ask for the final answer with tools disabled.
    if logger:
        logger.warning("agentic fix loop stopped without edits; forcing final edit response")
    forced = loop_messages + [{"role": "user", "content": "Tool use has ended. Return ONLY the final JSON object now: confidence, edits, and optionally a \"fixes\" map of complete new-file contents."}]
    return _result_text(call_llm_fn(forced, None))


# ---------------------------------------------------------------------------
# Mutating build tools — the Copilot (OpenAI-style function calling) build
# agent. Lets a tool-capable API model build a feature in a throwaway
# checkout when no claude_cli mutating agent is approved for the deployment.
# Writes are limited to exact search/replace edits and new-file creation
# inside the checkout; there is no shell, no git and no delete.
# ---------------------------------------------------------------------------

# Read tools plus the write tools for the build agent.
BUILD_TOOLS = REPO_TOOLS + [
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": (
                "Replace ONE exact occurrence of `search` with `replace` in an existing repo file. "
                "`search` must match the file byte-for-byte (copy it from read_file output, including "
                "indentation) and must occur exactly once — add surrounding lines to make it unique. "
                "The file's syntax is re-checked after the edit and the result is returned."),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Repo-relative file path."},
                    "search": {"type": "string", "description": "Exact existing text to replace (unique in the file)."},
                    "replace": {"type": "string", "description": "Replacement text."},
                },
                "required": ["path", "search", "replace"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_file",
            "description": "Create a NEW repo file with the given content. Fails if the file already exists — use edit_file for existing files.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Repo-relative path of the new file."},
                    "content": {"type": "string", "description": "Full file content."},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_syntax",
            "description": "Syntax-check a repo file (.py via compile, .js/.mjs/.cjs via node --check, .sh via bash -n, .json via a JSON parse).",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Repo-relative file path."}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_tests",
            "description": "Run pytest on repo-relative test file or directory paths with optional -k filter. Returns JSON with ok, returncode, and output.",
            "parameters": {
                "type": "object",
                "properties": {
                    "paths": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Repo-relative test file or directory paths."
                    },
                    "keyword": {
                        "type": "string",
                        "description": "Optional safe pytest -k filter expression."
                    }
                },
                "required": []
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_checks",
            "description": "Run syntax checks on repo-relative .py or .js files (defaults to currently modified files). Returns JSON with ok, checked count, and errors.",
            "parameters": {
                "type": "object",
                "properties": {
                    "paths": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Repo-relative .py or .js files to check (defaults to currently modified files)."
                    }
                },
                "required": []
            },
        },
    },
]

# Extra system-prompt text for the build agent.
_BUILD_AGENT_INSTRUCTIONS = (
    "You are working through function-calling tools scoped to a throwaway git checkout: "
    "grep, read_file, list_dir (read), edit_file and create_file (write), check_syntax. "
    "Make the changes yourself with edit_file/create_file — describing a change in prose "
    "does NOT apply it. Read the exact surrounding code before every edit_file call and "
    "copy `search` verbatim from read_file output. Keep each edit small and unique. Fix any "
    "syntax error the tools report before moving on. When every change is made, reply with "
    "ONLY the requested JSON summary object (no prose, no code fences)."
)

# Sent when the build agent replies in prose without making changes.
_BUILD_PROSE_NUDGE = (
    "Your last reply had no tool call and no JSON summary. If work remains, make the change "
    "now with edit_file/create_file (prose does not modify files). If everything is done, "
    "reply with ONLY the JSON summary object.")

# Folders the build agent may never write to.
_PROTECTED_DIRS = {".git", "_lm", ".venv", "venv", "node_modules", "__pycache__"}


def check_file_syntax(path: str, timeout_s: int = 60) -> Dict[str, Any]:
    """Language-aware syntax check of one file. Returns {"ok": bool,
    "checker": str, "output": str}; ok is True when no checker applies or the
    checker binary is unavailable (reported in `checker`)."""
    # Imported lazily; only needed when a check runs.
    import shutil
    import subprocess

    # Pick the checker from the file extension.
    ext = os.path.splitext(path)[1].lower()
    try:
        # Python: compile it in-process.
        if ext == ".py":
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                compile(f.read(), path, "exec")
            return {"ok": True, "checker": "python-compile", "output": ""}
        # JSON: parse it in-process.
        if ext == ".json":
            with open(path, "r", encoding="utf-8") as f:
                json.load(f)
            return {"ok": True, "checker": "json", "output": ""}
        # JS and shell: use an external checker (node / bash).
        if ext in (".js", ".mjs", ".cjs"):
            argv, checker = ["node", "--check", path], "node --check"
        elif ext in (".sh", ".bash"):
            argv, checker = ["bash", "-n", path], "bash -n"
        # No checker for this file type: treat as OK.
        else:
            return {"ok": True, "checker": "none", "output": ""}
    # A syntax error or read failure is reported back.
    except SyntaxError as e:
        return {"ok": False, "checker": "python-compile", "output": f"line {e.lineno}: {e.msg}"}
    except (ValueError, OSError) as e:
        return {"ok": False, "checker": "json" if ext == ".json" else "read", "output": str(e)}
    # External checker missing: treat as OK but say so.
    if not shutil.which(argv[0]):
        return {"ok": True, "checker": f"{checker} (unavailable)", "output": ""}
    # Run the checker and return its result (last 2000 chars of output).
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return {"ok": False, "checker": checker, "output": "syntax check timed out"}
    out = (proc.stderr or proc.stdout or "").strip()
    return {"ok": proc.returncode == 0, "checker": checker, "output": out[-2000:]}


class MutatingRepoToolExecutor(RepoToolExecutor):
    """RepoToolExecutor plus edit_file/create_file/check_syntax. Remembers
    each touched file's original content so a failed agent run can be rolled
    back before the next candidate model starts on the same checkout."""

    def __init__(self, repo_checkout_path: str, **kwargs: Any):
        """Set up the base executor, plus storage for original file contents, an edit count, and test status."""
        super().__init__(repo_checkout_path, **kwargs)
        self._originals: Dict[str, Optional[bytes]] = {}
        self._edit_ops: List[Dict[str, str]] = []
        self.edits = 0
        self._last_tests_passed: Optional[bool] = None

    def _resolve_writable(self, path: Optional[str]) -> str:
        """Resolve a path for writing, refusing the repo root and protected folders."""
        if not path:
            raise ValueError("path is required")
        target = self._resolve(path)
        parts = self._relpath(target).split("/")
        if target == self.root or any(p in _PROTECTED_DIRS for p in parts):
            raise ValueError("writes to this path are not allowed")
        return target

    def _remember(self, target: str) -> None:
        """Save a file's original content (None if it is new) the first time it is touched."""
        # Only the first copy matters.
        if target in self._originals:
            return
        if os.path.exists(target):
            with open(target, "rb") as f:
                self._originals[target] = f.read()
        else:
            self._originals[target] = None

    def changed_paths(self) -> List[str]:
        """List the repo-relative paths this executor has touched."""
        return sorted(self._relpath(p) for p in self._originals)

    def rollback(self, *, strict: bool = False) -> None:
        """Undo every edit; strict callers must not continue after a failed restore."""
        failures = []
        # Restore each touched file; errors are ignored so the rest still get restored.
        for target, original in self._originals.items():
            try:
                if original is None:
                    if os.path.exists(target):
                        os.remove(target)
                else:
                    with open(target, "wb") as f:
                        f.write(original)
            except OSError as exc:
                failures.append(f"{self._relpath(target)}: {exc}")
        if failures and strict:
            raise OSError("Could not restore the fix checkout: " + "; ".join(failures))
        # Clear the record and the edit count.
        self._originals.clear()
        self._edit_ops.clear()
        self.edits = 0

    def check_syntax(self, path: str) -> str:
        """Run the syntax check on a repo file and return the result as JSON."""
        target = self._resolve(path)
        if not os.path.isfile(target):
            raise ValueError("path is not a file")
        return self._bounded_json({"path": self._relpath(target), **check_file_syntax(target)})

    def edit_file(self, path: str, search: Optional[str], replace: Optional[str]) -> str:
        """Replace one exact, unique match of `search` in a file, then syntax-check it."""
        # The file must exist and the search text must be given.
        target = self._resolve_writable(path)
        if not os.path.isfile(target):
            raise ValueError("file does not exist — use create_file for new files")
        if not search:
            raise ValueError("search must be non-empty exact text from the file")
        # Read with universal newlines, like read_file and parse_and_apply, so CRLF
        # files match the LF text the model saw; keep CRLF endings when writing.
        with open(target, "rb") as f:
            crlf = b"\r\n" in f.read()
        with open(target, "r", encoding="utf-8") as f:
            text = f.read()
        search = search.replace("\r\n", "\n")
        replace = (replace or "").replace("\r\n", "\n")
        # The search text must occur exactly once.
        count = text.count(search)
        if count == 0:
            raise ValueError("search text not found — re-read the file and copy it exactly "
                             "(whitespace and indentation included)")
        if count > 1:
            raise ValueError(f"search text occurs {count} times — include more surrounding "
                             "lines so it matches exactly once")
        # Save the original for rollback, then write the change.
        self._remember(target)
        with open(target, "w", encoding="utf-8", newline="\r\n" if crlf else "\n") as f:
            f.write(text.replace(search, replace or "", 1))
        self._edit_ops.append({"file": self._relpath(target), "search": search, "replace": replace or ""})
        self.edits += 1
        # Return the result with a fresh syntax check.
        return self._bounded_json({"path": self._relpath(target), "edited": True,
                                   "syntax": check_file_syntax(target)})

    def create_file(self, path: str, content: Optional[str]) -> str:
        """Create a new file (failing if it exists), then syntax-check it."""
        # Refuse to overwrite an existing file.
        target = self._resolve_writable(path)
        if os.path.exists(target):
            raise ValueError("file already exists — use edit_file to change it")
        # Save "did not exist" for rollback, create parent folders, then write.
        self._remember(target)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="") as f:
            f.write(content or "")
        self.edits += 1
        return self._bounded_json({"path": self._relpath(target), "created": True,
                                   "syntax": check_file_syntax(target)})

    def run_tests(self, paths: Optional[List[str]] = None, keyword: Optional[str] = None) -> str:
        """Run pytest on repo-relative paths with optional -k filter; returns ok/returncode/output.

        Resolves paths via _resolve (rejecting traversal and absolute paths), validates keyword
        for safe characters only, finds test runner from venvs, and executes pytest with timeout.
        """
        import subprocess
        import shutil
        import sys
        import re

        # Resolve paths: reject non-strings, traversal, and absolute paths.
        resolved = []
        if paths:
            for p in paths:
                if not isinstance(p, str):
                    raise ValueError("path must be a string")
                target = self._resolve(p)
                resolved.append(target)

        # Default to ["tests"] if no paths provided and tests dir exists.
        if not resolved:
            tests_dir = os.path.join(self.root, "tests")
            if os.path.isdir(tests_dir):
                resolved.append(tests_dir)
            else:
                resolved.append(self.root)

        # Validate keyword: allow only safe characters (no shell injection).
        if keyword:
            if not re.match(r"^[A-Za-z0-9_ .:-]+$", keyword):
                return self._bounded_json({
                    "ok": False, "returncode": -1, "output": "Invalid keyword expression",
                    "errors": ["Keyword contains unsafe characters"]
                })

        # Find test runner from available venvs.
        runner = None
        for venv_rel in ["core/venv/bin/python", "venv/bin/python", ".venv/bin/python"]:
            venv_py = os.path.join(self.root, venv_rel)
            if os.path.isfile(venv_py) and os.access(venv_py, os.X_OK):
                try:
                    result = subprocess.run(
                        [venv_py, "-m", "pytest", "--version"],
                        capture_output=True, timeout=10
                    )
                    if result.returncode == 0:
                        runner = venv_py
                        break
                except (subprocess.TimeoutExpired, OSError):
                    continue

        # Build pytest command: only pass "-m pytest" to a Python interpreter, never to the pytest binary.
        use_module = True
        if not runner:
            try:
                if subprocess.run([sys.executable, "-m", "pytest", "--version"],
                                  capture_output=True, timeout=10).returncode == 0:
                    runner = sys.executable
            except (subprocess.TimeoutExpired, OSError):
                runner = None
        if not runner:
            runner = shutil.which("pytest")
            if runner:
                use_module = False
            else:
                runner = sys.executable

        # Build pytest command: use core/ dir if all paths are core-relative.
        all_core = bool(resolved) and os.path.isdir(os.path.join(self.root, "core")) and all(
            p.startswith("core/") for p in (paths or [])
        )
        cmd = [runner, "-m", "pytest", "-q", "--tb=short"] if use_module else [runner, "-q", "--tb=short"]
        if resolved:
            # Strip "core/" prefix for pytest when running from core/ dir.
            pytest_paths = [p[5:] if p.startswith("core/") else p for p in (self._relpath(r) for r in resolved)]
            cmd.extend(pytest_paths)
        if keyword:
            cmd.extend(["-k", keyword])

        # Set cwd to core/ if all paths are core-relative, else use self.root.
        cwd = os.path.join(self.root, "core") if all_core else self.root
        env = os.environ.copy()
        env["PYTHONPATH"] = "."

        # Run pytest with timeout.
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90, cwd=cwd, env=env)
            self._last_tests_passed = (proc.returncode == 0)
            return self._bounded_json({
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "output": (proc.stdout or "") + (proc.stderr or "")
            })
        except subprocess.TimeoutExpired:
            self._last_tests_passed = False
            return self._bounded_json({
                "ok": False, "returncode": -1, "output": "Test execution timed out"
            })
        except Exception as e:
            self._last_tests_passed = False
            return self._bounded_json({
                "ok": False, "returncode": -1, "output": f"Test execution failed: {str(e)}"
            })

    def run_checks(self, paths: Optional[List[str]] = None) -> str:
        """Run syntax checks on repo-relative .py/.js files; defaults to modified files.

        Resolves paths via _resolve, checks each file using compile/compile/node --check,
        and returns ok/checked count/errors.
        """
        import sys

        # Resolve paths: reject non-strings, traversal, and absolute paths.
        resolved = []
        if paths:
            for p in paths:
                if not isinstance(p, str):
                    continue
                try:
                    target = self._resolve(p)
                    resolved.append(target)
                except (ValueError, TypeError):
                    pass

        # Default to currently modified files.
        if not resolved and self._originals:
            resolved = [t for t in self._originals.keys() if t is not None]

        # Check each file for syntax errors.
        errors = []
        for target in resolved:
            if not os.path.isfile(target):
                errors.append(f"{self._relpath(target)}: file not found")
                continue
            result = check_file_syntax(target, timeout_s=60)
            if not result.get("ok", False):
                errors.append(f"{self._relpath(target)}: {result.get('output', 'syntax error')}")

        return self._bounded_json({
            "ok": not errors,
            "checked": len(resolved),
            "errors": errors
        })

    def execute(self, name: str, args: Dict[str, Any]) -> str:
        """Run a write tool by name; read tools fall through to the base executor."""
        # Dispatch to the write tools.
        try:
            if name == "edit_file":
                return self.edit_file(args.get("path"), args.get("search"), args.get("replace"))
            if name == "create_file":
                return self.create_file(args.get("path"), args.get("content"))
            if name == "check_syntax":
                return self.check_syntax(args.get("path"))
            if name == "run_tests":
                return self.run_tests(paths=args.get("paths"), keyword=args.get("keyword"))
            if name == "run_checks":
                return self.run_checks(paths=args.get("paths"))
        # Report the error to the model so it can correct itself.
        except Exception as e:  # noqa: BLE001 - tool errors are returned to the model
            return self._bounded_json({"error": str(e), "tool": name})
        return super().execute(name, args)


def _compact_history(messages: List[Dict[str, Any]], budget_chars: int, keep_recent: int = 8) -> None:
    """Elide the oldest tool results once the conversation outgrows the
    model's context budget. A 40-step build over a 7,000-line file would
    otherwise overflow a 64K-token window; earlier reads can be re-done."""
    def _size() -> int:
        """Return the total length of all message contents."""
        return sum(len(str(m.get("content") or "")) for m in messages)

    # Under budget: nothing to do.
    if _size() <= budget_chars:
        return
    # Shorten older tool results, oldest first, keeping the most recent ones intact.
    tool_idx = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    for i in tool_idx[:-keep_recent] if keep_recent else tool_idx:
        if len(str(messages[i].get("content") or "")) > 200:
            messages[i]["content"] = "[elided earlier tool output — call the tool again if still needed]"
            if _size() <= budget_chars:
                return


def run_mutating_agent(call_llm_fn: Callable[[List[Dict[str, Any]], Optional[List[Dict[str, Any]]]], Any],
                       messages: List[Dict[str, Any]], repo_checkout_path: str, *, max_iterations: int = 40,
                       max_result_chars: int = 12000, context_budget_chars: int = 160000,
                       logger: Any = None, checkpoint=None, resume_state=None) -> str:
    """Bounded build loop for a function-calling model: the model edits the
    checkout through BUILD_TOOLS and finishes with a JSON summary. On an
    exception (provider error mid-run) every file it touched is restored, so
    the next candidate starts from the same tree this one did."""
    # Set up the executor and a copy of the conversation.
    executor = MutatingRepoToolExecutor(repo_checkout_path, max_output_chars=max_result_chars)
    saved = resume_state or {}
    if not isinstance(saved, dict):
        raise ValueError("Invalid saved build state")
    if saved and (not isinstance(saved.get("messages"), list) or not saved["messages"]
                  or any(not isinstance(m, dict) or m.get("role") not in
                         ("system", "user", "assistant", "tool") for m in saved["messages"])):
        raise ValueError("Invalid saved build conversation")
    loop_messages = [dict(m) for m in saved.get("messages", messages)]
    # Add the build instructions to the system message, or insert one if missing.
    if not saved:
        for msg in loop_messages:
            if msg.get("role") == "system":
                msg["content"] = (msg.get("content") or "") + "\n\n" + _BUILD_AGENT_INSTRUCTIONS
                break
        else:
            loop_messages.insert(0, {"role": "system", "content": _BUILD_AGENT_INSTRUCTIONS})
    # Step limit and how many prose replies we will nudge.
    max_iterations = max(1, int(max_iterations or 40))
    step = saved.get("step", 0)
    if type(step) is not int or not 0 <= step <= max_iterations:
        raise ValueError("Invalid saved build iteration")
    prose_nudges_left = saved.get("prose_nudges_left", 3)
    executor.edits = saved.get("edits", 0)
    if (type(prose_nudges_left) is not int or not 0 <= prose_nudges_left <= 3
            or type(executor.edits) is not int or executor.edits < 0):
        raise ValueError("Invalid saved build counters")

    def save_turn(index):
        """Persist the conversation and host edits before inference can be interrupted."""
        if checkpoint:
            checkpoint({"messages": loop_messages, "step": index,
                        "prose_nudges_left": prose_nudges_left, "edits": executor.edits})

    try:
        # Each step: trim old history, ask the model and handle its reply.
        for step in range(step, max_iterations):
            _compact_history(loop_messages, context_budget_chars)
            save_turn(step)
            result = call_llm_fn(loop_messages, BUILD_TOOLS)
            # A plain (non-dict) reply is final.
            if not isinstance(result, dict):
                return str(result or "")
            tool_calls = result.get("tool_calls") or []
            text = result.get("text") or ""
            # No tool calls: accept JSON once edits were made (or nudges are used up) ...
            if not tool_calls:
                if ("{" in text and executor.edits) or prose_nudges_left <= 0:
                    return text
                # ... otherwise nudge the model to make changes or give the summary.
                prose_nudges_left -= 1
                if logger:
                    logger.info("build agent loop: reply had no tool call%s; nudging",
                                "" if executor.edits else " and no edits made yet")
                loop_messages.append({"role": "assistant", "content": text})
                loop_messages.append({"role": "user", "content": _BUILD_PROSE_NUDGE if executor.edits else (
                    "You have not changed any file yet. Implement the feature now with "
                    "edit_file/create_file; reply with the JSON summary only after the edits are made.")})
                continue
            # Record the tool calls, then run each one and add its result.
            loop_messages.append({"role": "assistant", "content": text, "tool_calls": tool_calls})
            for tc in tool_calls:
                name, args = _tool_name_and_args(tc)
                content = executor.execute(name, args)
                # Cut long results to the limit.
                if len(content) > max_result_chars:
                    content = content[:max_result_chars] + "…"
                loop_messages.append({
                    "role": "tool",
                    "tool_call_id": tc.get("id") or name or "repo_tool",
                    "name": name or "repo_tool",
                    "content": content,
                })
        # Out of steps: ask for the final summary with tools disabled.
        if logger:
            logger.warning("build agent loop reached its %d-step cap after %d edit(s); "
                           "asking for the final summary", max_iterations, executor.edits)
        _compact_history(loop_messages, context_budget_chars)
        save_turn(max_iterations)
        forced = loop_messages + [{"role": "user", "content": (
            "Tool step limit reached. Reply with ONLY the JSON summary now, listing any "
            "unfinished touch-point under touchpoints_skipped.")}]
        return _result_text(call_llm_fn(forced, None))
    # Any failure: undo all changes so the next model starts from a clean tree.
    except Exception:
        executor.rollback()
        raise


_LOCAL_FIX_EDIT_INSTRUCTIONS = (
    "Use the supplied repository tools to inspect and make the fix. Read each file "
    "with read_file immediately before each edit_file call. Use create_file for new "
    "files, run_checks and run_tests to validate changes, and correct any reported "
    "syntax errors or test failures. When finished return only JSON with confidence "
    "from 0 to 1; do not repeat tool edits in the final JSON. If no code change is "
    "needed, return a no_change explanation. The host converts tool edits into the "
    "existing reviewed fix format."
)


class LocalFixError(ValueError):
    """A local model did not complete a usable tool-based fix."""


class LocalFixRollbackError(RuntimeError):
    """A temporary fix checkout could not be restored safely."""


def run_local_fix_agent(call_llm_fn, messages, repo_checkout_path, *, max_iterations=40,
                        max_result_chars=12000):
    """Turn guarded temporary edits into the normal fix response, then restore the tree.

    When changed files exist: parse final with markdown-safe _parse_local_fix_final,
    allow prose/markdown, omit confidence (default to 0.9 if tests passed), and return
    JSON with edits/fixes preserved. When no changes: raise LocalFixError on empty final.
    """
    executor = MutatingRepoToolExecutor(repo_checkout_path, max_output_chars=max_result_chars)
    conversation = [dict(message) for message in messages]
    conversation.insert(0, {"role": "system", "content": _LOCAL_FIX_EDIT_INSTRUCTIONS})
    read_paths, syntax_errors = set(), {}
    created_dirs = set()

    def _parse_local_fix_final(raw_text: str) -> dict:
        """Parse LLM final output, stripping optional markdown fences and returning dict or {}.

        Strips ```json ... ``` or ``` ... ``` fences, then attempts json.loads; returns {}
        on parse failure or non-dict result to allow prose/markdown final responses.
        """
        import re
        # Strip markdown fences: ```json ... ``` or ``` ... ```
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.MULTILINE)
        cleaned = cleaned.strip()
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict):
                return parsed
        except (json.JSONDecodeError, ValueError):
            pass
        return {}

    try:
        # Run bounded pool turns against the temporary checkout.
        for _ in range(max(1, int(max_iterations))):
            _compact_history(conversation, 78000, keep_recent=2)
            result = call_llm_fn(conversation, BUILD_TOOLS)
            if not isinstance(result, dict):
                raise LocalFixError("Local fix agent returned an invalid response")
            # Host nudge: the model proposed edits before reading. Ask for a read and
            # loop; each nudge uses one iteration, so the step limit bounds repeats.
            if result.get("host_nudge") is True:
                conversation.append({"role": "assistant", "content":
                                     "Final JSON not accepted: it proposes edits before a successful read_file."})
                conversation.append({"role": "user", "content":
                                     "Before proposing edits to existing files, use read_file to inspect repository source. Call read_file on each existing file you will change, then return the final JSON."})
                continue
            calls = result.get("tool_calls") or []
            if not calls:
                # Compute changed files FIRST (before any parsing).
                changed = {}
                for path, original in executor._originals.items():
                    with open(path, "rb") as source:
                        current = source.read()
                    if original != current:
                        changed[executor._relpath(path)] = (original, current)

                # When no files were modified: strict JSON validation as before.
                if not changed:
                    if syntax_errors:
                        raise LocalFixError("Local fix has unresolved syntax errors")
                    try:
                        final = json.loads(result.get("text") or "")
                    except ValueError as exc:
                        raise LocalFixError("Local fix final output is not valid JSON") from exc
                    if not isinstance(final, dict):
                        raise LocalFixError("Local fix agent must return a JSON object")
                    if executor.edits and not final.get("no_change"):
                        raise LocalFixError("Local fix tools made no net change")
                    return json.dumps(final)

                # When files were modified: parse loosely, allow prose/markdown, preserve edits.
                if syntax_errors:
                    raise LocalFixError("Local fix has unresolved syntax errors")

                final = _parse_local_fix_final(result.get("text") or "")

                # Pick confidence: use final["confidence"] if valid, else 0.9 if tests passed.
                confidence = final.get("confidence")
                if type(confidence) not in (int, float) or not 0 <= confidence <= 1:
                    confidence = 0.9 if getattr(executor, "_last_tests_passed", False) else 0.75

                edits = [op for op in executor._edit_ops
                         if op["file"] in changed and changed[op["file"]][0] is not None]
                fixes = {path: current.decode("utf-8")
                         for path, (original, current) in changed.items() if original is None}

                return json.dumps({"confidence": confidence, "edits": edits, "fixes": fixes})

            conversation.append({"role": "assistant", "content": result.get("text") or "",
                                 "tool_calls": calls})
            # Enforce a fresh source read and track syntax failures.
            # Abort immediately on any failed edit to avoid losing earlier failures.
            for call in calls:
                name, args = _tool_name_and_args(call)
                path = args.get("path")
                try:
                    target = executor._resolve(path) if path else None
                except (TypeError, ValueError):
                    target = None
                if name == "edit_file":
                    if target not in read_paths:
                        content = json.dumps({"error": "Read this file before editing it", "tool": name})
                        # Consume read authorization for this edit attempt.
                        read_paths.discard(target)
                    else:
                        # Consume read authorization before executing.
                        read_paths.discard(target)
                        content = executor.execute(name, args)
                elif name == "create_file":
                    if target:
                        parent = os.path.dirname(target)
                        while parent != executor.root and not os.path.exists(parent):
                            created_dirs.add(parent)
                            parent = os.path.dirname(parent)
                    content = executor.execute(name, args)
                else:
                    content = executor.execute(name, args)
                try:
                    outcome = json.loads(content)
                except (TypeError, ValueError):
                    outcome = None
                if name == "read_file" and target and (
                        isinstance(outcome, dict) and "content" in outcome and "error" not in outcome
                        or isinstance(content, str) and content.startswith('{"path": ')):
                    read_paths.add(target)
                if name in ("edit_file", "create_file"):
                    if not isinstance(outcome, dict) or "error" in outcome:
                        detail = outcome.get("error", "unknown") if isinstance(outcome, dict) else "invalid tool response"
                        raise LocalFixError(
                            f"Tool '{name}' failed on '{path or target}': {detail}")
                    if not outcome.get("syntax", {}).get("ok", False):
                        syntax_errors[target] = True
                    else:
                        syntax_errors.pop(target, None)
                conversation.append({"role": "tool", "tool_call_id": call.get("id") or name,
                                     "name": name, "content": content})
        raise LocalFixError("Local fix reached its tool-step limit before completing")
    finally:
        # Restore files and remove directories created by this temporary session.
        rollback_errors = []
        try:
            executor.rollback(strict=True)
        except OSError as exc:
            rollback_errors.append(str(exc))
        for directory in sorted(created_dirs, key=len, reverse=True):
            try:
                if os.path.isdir(directory):
                    os.rmdir(directory)
            except OSError as exc:
                rollback_errors.append(str(exc))
        if rollback_errors:
            raise LocalFixRollbackError("Could not restore the fix checkout: " + "; ".join(rollback_errors))