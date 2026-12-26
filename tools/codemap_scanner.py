#!/usr/bin/env python3
"""codemap_scanner -- a single-pass, stdlib-only codebase mapper.

Walks a repository, parses each ``.py`` file *exactly once* with the ``ast``
module, and (with lightweight regexes) indexes each ``.js`` / ``.rs`` file, then
emits ONE consolidated Markdown map describing:

  * every function / class definition (qualified name, compact signature,
    source location, first-line docstring); for JS/Rust, functions, classes,
    structs / enums / traits and their import specifiers,
  * every Python call site, resolved to a definition wherever it can be
    resolved statically (intra-module self-calls, or cross-module calls through
    an import binding), otherwise bucketed as an "unresolved receiver",
  * cross-module relationships: import edges (who depends on whom) and
    cross-module call edges, with fan-in / fan-out hotspots.

Import edges resolve across a **src layout** (packages under ``src/`` that are
not part of the import path) and across **relative imports** (``from . import``,
``from ..pkg import``), so repos such as tsa produce a real dependency graph.

Design goals
------------
* **Single parse per file.** The meaningful "single-pass" property: each source
  file is read and parsed one time. All cross-module *linking* happens in a
  post-parse join over in-memory tables -- it never re-reads source.
* **Stdlib only.** ``ast``, ``os``, ``sys``, ``pathlib``, ``argparse``,
  ``collections``, ``datetime``, ``re``, ``json``, ``time``. No third-party
  imports, so it runs anywhere a Python interpreter does.
* **Secret-safe.** It scans only ``*.py`` / ``*.js`` / ``*.rs`` files, refuses
  any path whose name matches a known secret pattern, and the output carries
  only identifiers, compact signatures and first-line docstrings -- never
  variable *values*.

Usage
-----
    python3 tools/codemap_scanner.py [ROOT] [options]
    python3 tools/codemap_scanner.py . --out tools/CODEMAP.md
    python3 tools/codemap_scanner.py . --max-defs 120 --top 40 --json tools/CODEMAP.json
"""

from __future__ import annotations

import argparse
import ast
import collections
import datetime
import json
import os
import re
import sys
import time

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

# Directories pruned from the walk (clearly non-repo junk).
DEFAULT_EXCLUDE_DIRS = {
    "venv", ".venv", "env", ".git", "__pycache__", "node_modules",
    ".pytest_cache", ".ruff_cache", ".mypy_cache", ".tox", "build",
    "dist", "site-packages", "site_packages", ".eggs", "dist-info",
}

# Any path (at any depth) whose final component matches one of these is skipped,
# even if it ends in .py. Kept in sync with the workspace secret-protection list.
SECRET_PATTERNS = [
    re.compile(r"^(?:\.env(?:\.lock|\..*)?|keys\.json|hub_secret\.json"
               r"|secrets?\.json|providers\.json|oauth_creds\.json"
               r"|admin_ops_token|\.aws|\.ssh)$", re.IGNORECASE),
    re.compile(r"\.key$", re.IGNORECASE),
    re.compile(r"secrets?_(?:py|json)$", re.IGNORECASE),
]


def is_secret_path(rel: str) -> bool:
    """True if the file's final path component looks like a secret store."""
    name = rel.replace(os.sep, "/").rsplit("/", 1)[-1]
    return any(p.match(name) for p in SECRET_PATTERNS)


# Source-file extensions we index, mapped to a short language tag.
LANG_EXTS = {".py": "py", ".js": "js", ".rs": "rs"}


def collect_files(root: str, exclude_dirs) -> list:
    """Return [(abs_path, rel_path, lang), ...] for every scannable file.

    Scannable = ``*.py`` (full AST) plus ``*.js`` / ``*.rs`` (lightweight
    regex index). Secret-named paths are still skipped.
    """
    skip = set(exclude_dirs)
    found = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        # Prune junk dirs in-place so os.walk never descends into them.
        dirnames[:] = [d for d in dirnames if d not in skip]
        for fn in filenames:
            lang = LANG_EXTS.get(os.path.splitext(fn)[1])
            if lang is None:
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, root)
            if is_secret_path(rel):
                continue
            found.append((full, rel, lang))
    found.sort(key=lambda p: p[1])
    return found


def detect_src_root(root: str, rels) -> str:
    """Return the source-root subdir (``"src"``) for a src-layout repo, else ``""``.

    A src layout keeps the real packages under a top-level ``src/`` that is
    *not* itself a package (no ``src/__init__.py``). Imports in such repos use
    the package name without the ``src/`` prefix (``from tsa.config import x``),
    so ``src/`` must be stripped from module ids for import edges to resolve.
    """
    cand = os.path.join(root, "src")
    if not os.path.isdir(cand):
        return ""
    if os.path.isfile(os.path.join(cand, "__init__.py")):
        return ""
    if any(r.replace(os.sep, "/").startswith("src/") for r in rels):
        return "src"
    return ""


def _strip_src_root(rel: str, src_root: str) -> str:
    """Drop a leading source-root prefix (e.g. ``src/``) from a rel path."""
    rel = rel.replace(os.sep, "/")
    if src_root:
        prefix = src_root.strip("/") + "/"
        if rel.startswith(prefix):
            rel = rel[len(prefix):]
    return rel


def module_name(rel: str, src_root: str = "") -> str:
    """Map a repo-relative source path to a canonical dotted module id.

    * Python: dotted package path with any source-root prefix stripped.
    * JS / Rust: path-derived id (final extension dropped, ``/`` -> ``.``).
    """
    rel = _strip_src_root(rel, src_root)
    if rel.endswith(".py"):
        if rel.endswith("/__init__.py"):
            pkg = rel[: -len("/__init__.py")]
            # Package dirs must be dotted like every other module id, or
            # "from pkg import x" will not match the package module.
            return pkg.replace("/", ".") if pkg else "<root>"
        if rel == "__init__.py":
            return "<root>"
        return rel[:-3].replace("/", ".")  # strip ".py", slash -> dot
    dot = rel.rfind(".")
    if dot > 0:
        rel = rel[:dot]
    return rel.replace("/", ".")


def package_for(rel: str, src_root: str = "") -> str:
    """Dotted package that *contains* a Python file (i.e. its directory).

    For an ``__init__.py`` this is the package the file itself represents --
    exactly what relative imports (``from . import x``) must resolve against,
    which is why package is derived from the directory rather than from
    ``module.rsplit(".")`` (that yields the parent, breaking ``__init__``).
    """
    rel = _strip_src_root(rel, src_root)
    d = rel.rsplit("/", 1)[0] if "/" in rel else ""
    return d.replace("/", ".")


# --------------------------------------------------------------------------
# Per-file parsing
# --------------------------------------------------------------------------

class ModuleRecord:
    """Everything gathered from one parsed file (the in-memory "page" of the map)."""

    __slots__ = ("rel", "module", "line_count", "ok", "error", "lang",
                 "top_defs", "counts", "import_roots", "aliases",
                 "raw_calls", "package", "top_level_names")

    def __init__(self, rel, module, package, lang="py"):
        self.rel = rel
        self.module = module
        self.package = package  # dotted package the module lives in ("", "a", "a.b")
        self.lang = lang        # "py" | "js" | "rs"
        self.line_count = 0
        self.ok = False
        self.error = None
        self.top_defs = []            # [ {name, kind, line, sig, doc, is_class, methods} ]
        self.counts = {"funcs": 0, "classes": 0, "methods": 0, "lambdas": 0, "calls": 0}
        self.import_roots = set()     # raw dotted names touched by import statements
        self.aliases = {}             # bound name -> dotted module it came from
        self.raw_calls = collections.Counter()  # raw callee descriptors, resolved later


def _ex(node) -> str:
    """Unparse an expression node to a short string (3.9+ ast.unparse)."""
    try:
        return ast.unparse(node)
    except Exception:
        return "?"


def signature(node) -> str:
    """Compact, single-line signature for a function/method (approximate)."""
    try:
        a = node.args
        pos = []
        posonly = list(getattr(a, "posonlyargs", []) or [])
        positional = list(a.args)
        allpos = posonly + positional
        nd = len(a.defaults)
        base = len(allpos) - nd
        for i, arg in enumerate(allpos):
            s = arg.arg
            if arg.annotation:
                s += ": " + _ex(arg.annotation)
            if i >= base:
                s += "=" + _ex(a.defaults[i - base])
            pos.append(s)
        if a.vararg:
            s = "*" + a.vararg.arg
            if a.vararg.annotation:
                s += ": " + _ex(a.vararg.annotation)
            pos.append(s)
        kw = []
        kw_defaults = a.kw_defaults or [None] * len(a.kwonlyargs)
        for arg, kd in zip(a.kwonlyargs, kw_defaults):
            s = arg.arg
            if arg.annotation:
                s += ": " + _ex(arg.annotation)
            if kd is not None:
                s += "=" + _ex(kd)
            kw.append(s)
        if kw:
            if not a.vararg:
                pos.append("*")  # keyword-only marker
            pos.extend(kw)
        if a.kwarg:
            s = "**" + a.kwarg.arg
            if a.kwarg.annotation:
                s += ": " + _ex(a.kwarg.annotation)
            pos.append(s)
        sig = f"{node.name}(" + ", ".join(pos) + ")"
        if node.returns:
            sig += " -> " + _ex(node.returns)
        return sig
    except Exception:
        return node.name + "(...)"


def class_sig(node) -> str | None:
    """Compact signature for a class (bases + keyword args). None if plain."""
    try:
        bases = ", ".join(_ex(b) for b in node.bases)
        kwargs = ", ".join(f"{k.arg}={_ex(k.value)}" for k in node.keywords)
        joined = ", ".join(x for x in (bases, kwargs) if x)
        return f"({joined})" if joined else None
    except Exception:
        return None


def doc_head(node, limit=80) -> str:
    """First non-empty line of a docstring, truncated."""
    try:
        d = ast.get_docstring(node, clean=True)
    except Exception:
        return ""
    if not d:
        return ""
    line = next((l.strip() for l in d.strip().splitlines() if l.strip()), "")
    if len(line) > limit:
        line = line[: limit - 1] + "\u2026"
    return line


def _flatten_attr(node):
    """For a Call whose callee is a (possibly nested) attribute, return
    (root_name, [attr, ...]). root_name is None when the chain does not start
    at a bare Name."""
    attrs = []
    while isinstance(node, ast.Attribute):
        attrs.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        return node.id, list(reversed(attrs))
    return None, list(reversed(attrs))


def scan_module(tree, rec: ModuleRecord) -> None:
    """Walk a parsed tree exactly once, filling `rec`."""
    top_level_names = set()      # filled fully, then used to resolve calls
    call_defs_by = {}            # (module, name) -> def meta, built post-walk

    def update_line(n):
        ln = getattr(n, "lineno", None)
        if ln and ln > rec.line_count:
            rec.line_count = ln

    def handle(child, scope, is_class_parent):
        # Function / async function
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            is_method = is_class_parent
            rec.counts["methods" if is_method else "funcs"] += 1
            newscope = scope + [child.name]
            if scope == []:  # top-level definition
                top_level_names.add(child.name)
                rec.top_defs.append({
                    "name": child.name,
                    "kind": "async" if isinstance(child, ast.AsyncFunctionDef) else "def",
                    "line": child.lineno,
                    "sig": signature(child),
                    "doc": doc_head(child),
                    "is_class": False,
                    "methods": 0,
                })
            handle_children(child, newscope, is_class_parent=False)
            return

        # Class
        if isinstance(child, ast.ClassDef):
            rec.counts["classes"] += 1
            newscope = scope + [child.name]
            if scope == []:
                top_level_names.add(child.name)
                rec.top_defs.append({
                    "name": child.name,
                    "kind": "class",
                    "line": child.lineno,
                    "sig": class_sig(child),
                    "doc": doc_head(child),
                    "is_class": True,
                    "methods": 0,
                })
            handle_children(child, newscope, is_class_parent=True)
            return

        # Lambda (anonymous; count but do not name)
        if isinstance(child, ast.Lambda):
            rec.counts["lambdas"] += 1

        # Call site -- stored raw, resolved after the walk (need full symbol set)
        if isinstance(child, ast.Call):
            rec.counts["calls"] += 1
            if isinstance(child.func, ast.Name):
                rec.raw_calls[("bare", child.func.id)] += 1
            elif isinstance(child.func, ast.Attribute):
                root, attrs = _flatten_attr(child.func)
                rec.raw_calls[("attr", root, tuple(attrs))] += 1
            else:
                rec.raw_calls[("other",)] += 1

        # Import statements
        if isinstance(child, ast.Import):
            for alias in child.names:
                full = alias.name
                top = full.split(".")[0]
                if alias.asname:
                    rec.aliases[alias.asname] = full
                else:
                    rec.aliases[top] = top
                rec.import_roots.add(full)
            handle_children(child, scope, is_class_parent)
            return

        if isinstance(child, ast.ImportFrom):
            base = _resolve_from_module(rec, child)
            if base is not None:
                for alias in child.names:
                    rec.aliases[alias.asname or alias.name] = base
                    rec.import_roots.add(base)
            handle_children(child, scope, is_class_parent)
            return

        handle_children(child, scope, is_class_parent)

    def handle_children(node, scope, is_class_parent):
        for child in ast.iter_child_nodes(node):
            update_line(child)
            handle(child, scope, is_class_parent)

    handle_children(tree, [], is_class_parent=False)

    # Expose the module-level name set for the later call-resolution join.
    rec.top_level_names = top_level_names


def _resolve_from_module(rec, node):
    """Resolve a `from ... import` statement to a dotted local module root."""
    if node.module is None:
        # `from . import x` / `from ..y import z` -- relative to this package.
        lvl = node.level
        parts = rec.package.split(".") if rec.package else []
        parts = parts[: len(parts) - (lvl - 1)]
        return ".".join(parts) if parts else "<root>"
    base = node.module
    if node.level:
        # relative import: drop (level-1) trailing package segments
        parts = (rec.package.split(".") if rec.package else [])
        parts = parts[: max(0, len(parts) - (node.level - 1))]
        parts = parts + base.split(".")
        return ".".join(parts)
    return base


def parse_file(full: str) -> tuple:
    """Parse one file, returning (ast.Module or None, error string or None)."""
    try:
        with open(full, "r", encoding="utf-8", errors="replace") as fh:
            src = fh.read()
    except Exception as exc:  # unreadable / permission
        return None, f"read error: {exc}"
    try:
        tree = ast.parse(src, filename=full)
    except SyntaxError as exc:
        return None, f"syntax error (line {exc.lineno}): {exc.msg}"
    except Exception as exc:  # e.g. 3.10+ syntax under 3.9
        return None, f"parse error: {type(exc).__name__}: {exc}"
    return tree, None


# --------------------------------------------------------------------------
# Lightweight regex indexing for JS / Rust
# --------------------------------------------------------------------------
# These languages have no stdlib AST, so we approximate with regexes. The goal
# is a compact symbol + import index (enough for a dependency map), not a
# faithful parse. Comments are masked (blanked out, newlines preserved) so line
# numbers stay accurate and commented-out code is not indexed.

_COMMENT_BLOCK_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_COMMENT_LINE_RE = re.compile(r"(?<!:)//[^\n]*")  # (?<!:) spares http:// URLs

_JS_IMPORT_FROM_RE = re.compile(
    r"\b(?:import|export)\b[^\n]*?\bfrom\s*['\"]([^'\"\n]+)['\"]")
_JS_IMPORT_BARE_RE = re.compile(r"\bimport\s*['\"]([^'\"\n]+)['\"]")
_JS_REQUIRE_RE = re.compile(r"\brequire\s*\(\s*['\"]([^'\"\n]+)['\"]\s*\)")
_JS_FUNC_RE = re.compile(
    r"\b(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*\(")
_JS_ARROW_RE = re.compile(
    r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s+)?"
    r"(?:\([^)\n]*\)|[A-Za-z_$][\w$]*)\s*=>")
_JS_CLASS_RE = re.compile(
    r"\b(?:export\s+)?(?:default\s+)?class\s+([A-Za-z_$][\w$]*)")

_RS_USE_RE = re.compile(r"\b(?:pub\s+)?use\s+(?:<[^>\n]*>\s*)?([^;\n]+);")
_RS_FN_RE = re.compile(r"\b(?:(?:pub|async|unsafe|extern)\s+)*fn\s+([A-Za-z_]\w*)")
_RS_STRUCT_RE = re.compile(r"\b(?:pub\s+)?struct\s+([A-Za-z_]\w*)")
_RS_ENUM_RE = re.compile(r"\b(?:pub\s+)?enum\s+([A-Za-z_]\w*)")
_RS_TRAIT_RE = re.compile(r"\b(?:pub\s+)?trait\s+([A-Za-z_]\w*)")


def _mask_comments(text: str) -> str:
    """Blank out ``//`` and ``/* */`` comments, preserving length + newlines."""
    text = _COMMENT_BLOCK_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)
    text = _COMMENT_LINE_RE.sub(lambda m: " " * len(m.group(0)), text)
    return text


def _line_at(text: str, pos: int) -> int:
    """1-based line number of a character offset."""
    return text.count("\n", 0, pos) + 1


def _add_def(rec, name, kind, line, sig, is_class):
    rec.top_defs.append({
        "name": name, "kind": kind, "line": line, "sig": sig,
        "doc": "", "is_class": is_class, "methods": 0,
    })


def scan_text(rel: str, text: str, lang: str, rec) -> None:
    """Regex-index one JS / Rust file into `rec` (no AST for these langs)."""
    rec.line_count = len(text.splitlines())
    if lang == "js":
        _scan_js(text, rec)
    elif lang == "rs":
        _scan_rs(text, rec)


def _scan_js(text: str, rec) -> None:
    src = _mask_comments(text)
    seen = set()

    def add(name, kind, pos, sig, is_class):
        key = (kind, name)
        if key in seen:
            return
        seen.add(key)
        rec.counts["classes" if is_class else "funcs"] += 1
        _add_def(rec, name, kind, _line_at(src, pos), sig, is_class)

    for rx in (_JS_IMPORT_FROM_RE, _JS_IMPORT_BARE_RE, _JS_REQUIRE_RE):
        for m in rx.finditer(src):
            rec.import_roots.add(m.group(1))
    for m in _JS_FUNC_RE.finditer(src):
        add(m.group(1), "func", m.start(), m.group(1) + "(...)", False)
    for m in _JS_ARROW_RE.finditer(src):
        add(m.group(1), "func", m.start(), m.group(1) + "(...)", False)
    for m in _JS_CLASS_RE.finditer(src):
        add(m.group(1), "class", m.start(), m.group(1), True)


def _scan_rs(text: str, rec) -> None:
    src = _mask_comments(text)
    seen = set()

    def add(name, kind, pos, sig, is_class):
        key = (kind, name)
        if key in seen:
            return
        seen.add(key)
        rec.counts["classes" if is_class else "funcs"] += 1
        _add_def(rec, name, kind, _line_at(src, pos), sig, is_class)

    for m in _RS_USE_RE.finditer(src):
        rec.import_roots.add(m.group(1).strip())
    for m in _RS_FN_RE.finditer(src):
        add(m.group(1), "func", m.start(), m.group(1) + "(...)", False)
    for m in _RS_STRUCT_RE.finditer(src):
        add(m.group(1), "struct", m.start(), m.group(1), True)
    for m in _RS_ENUM_RE.finditer(src):
        add(m.group(1), "enum", m.start(), m.group(1), True)
    for m in _RS_TRAIT_RE.finditer(src):
        add(m.group(1), "trait", m.start(), m.group(1), True)


# --------------------------------------------------------------------------
# Linking phase (post-parse join; no source re-read)
# --------------------------------------------------------------------------

def resolve_local(dotted: str, local_modules: set, src_root: str = "") -> str | None:
    """Longest dotted prefix of `dotted` that is a known local module.

    In a src-layout repo a literal ``src.foo`` import refers to the ``foo``
    package (``src/`` is the source root, not part of the import path), so a
    miss is retried with a leading ``<src_root>.`` stripped.
    """
    parts = dotted.split(".")
    for i in range(len(parts), 0, -1):
        cand = ".".join(parts[:i])
        if cand in local_modules:
            return cand
    if src_root and dotted.startswith(src_root + "."):
        return resolve_local(dotted[len(src_root) + 1:], local_modules)
    return None


def resolve_import_spec(spec: str, from_rel: str, rel_to_module: dict) -> str | None:
    """Resolve a JS/Rust import specifier to a module id, or None if external.

    Only repo-relative specifiers (``./x``, ``../x``) are unambiguously local;
    bare specifiers (``lodash``, ``crate::foo``) are treated as external.
    """
    spec = spec.strip()
    for sep in ("?", "#"):
        if sep in spec:
            spec = spec.split(sep)[0]
    if not (spec.startswith("./") or spec.startswith("../")
            or spec.startswith(".\\") or spec.startswith("..\\")
            or spec in (".", "..")):
        return None
    from_dir = os.path.dirname(from_rel.replace(os.sep, "/"))
    target = os.path.normpath(os.path.join(from_dir, spec.replace(os.sep, "/")))
    candidates = [target]
    candidates += [target + e for e in (".js", ".mjs", ".cjs", ".rs", ".py")]
    candidates += [target + "/index." + e for e in ("js", "mjs", "cjs", "rs")]
    for cand in candidates:
        mod = rel_to_module.get(cand)
        if mod:
            return mod
    return None


def link(records, args, src_root: str = "") -> dict:
    """Join per-module records into cross-module edges and call targets."""
    local_modules = {r.module for r in records if r.ok and r.module != "<root>"}
    local_modules.add("<root>")
    # rel path -> module id, for resolving JS/Rust relative import specifiers.
    rel_to_module = {r.rel.replace(os.sep, "/"): r.module
                     for r in records if r.ok}

    import_edges = collections.defaultdict(set)   # src -> {dst}
    call_targets = collections.Counter()          # (dst_module, name) -> count
    xmod_edges = collections.Counter()            # (src, dst) via calls -> count
    incoming_calls = collections.defaultdict(int) # module -> # calls landing here
    unresolved = 0
    self_calls = 0

    def resolve_callee(rec, key):
        nonlocal unresolved, self_calls
        kind = key[0]
        if kind == "bare":
            name = key[1]
            if name in rec.aliases:
                tgt = resolve_local(rec.aliases[name], local_modules, src_root)
                if tgt and tgt != rec.module:
                    call_targets[(tgt, name)] += 1
                    xmod_edges[(rec.module, tgt)] += 1
                    return
                elif tgt == rec.module:
                    call_targets[(rec.module, name)] += 1
                    self_calls += 1
                    return
                # unresolved or external
            elif name in rec.top_level_names:
                call_targets[(rec.module, name)] += 1
                self_calls += 1
                return
            unresolved += 1
            return
        if kind == "attr":
            root = key[1]
            attrs = key[2]
            if root in rec.aliases:
                tgt = resolve_local(rec.aliases[root], local_modules, src_root)
                if tgt and tgt != rec.module:
                    call_targets[(tgt, attrs[-1])] += 1
                    xmod_edges[(rec.module, tgt)] += 1
                    return
                if tgt == rec.module:
                    call_targets[(rec.module, attrs[-1])] += 1
                    self_calls += 1
                    return
            elif root in rec.top_level_names:
                call_targets[(rec.module, ".".join(attrs))] += 1
                self_calls += 1
                return
            unresolved += 1
            return
        unresolved += 1

    for rec in records:
        if not rec.ok:
            continue
        # import edges -- Python uses dotted names; JS/Rust use import
        # specifiers resolved against the indexed rel-path set.
        if rec.lang == "py":
            for raw in rec.import_roots:
                tgt = resolve_local(raw, local_modules, src_root)
                if tgt and tgt != rec.module:
                    import_edges[rec.module].add(tgt)
        else:
            for spec in rec.import_roots:
                tgt = resolve_import_spec(spec, rec.rel, rel_to_module)
                if tgt and tgt != rec.module:
                    import_edges[rec.module].add(tgt)
        # calls (Python AST only; JS/Rust records carry no raw_calls)
        if rec.lang == "py":
            for key, n in rec.raw_calls.items():
                resolve_callee(rec, key)

    # Derive incoming-call totals per module from the resolved call targets.
    for (m, _name), n in call_targets.items():
        incoming_calls[m] += n

    # fan-in per module
    fan_in = collections.defaultdict(set)
    for src, dsts in import_edges.items():
        for dst in dsts:
            fan_in[dst].add(src)

    return {
        "local_modules": local_modules,
        "import_edges": import_edges,
        "fan_in": fan_in,
        "call_targets": call_targets,
        "xmod_edges": xmod_edges,
        "incoming_calls": incoming_calls,
        "unresolved": unresolved,
        "self_calls": self_calls,
    }


# --------------------------------------------------------------------------
# Markdown rendering
# --------------------------------------------------------------------------

def _table(headers, rows) -> str:
    out = ["| " + " | ".join(headers) + " |",
           "| " + " | ".join("---" for _ in headers) + " |"]
    for r in rows:
        out.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(out)


def render(repo: str, records, linked: dict, args) -> str:
    ok = [r for r in records if r.ok]
    failed = [r for r in records if not r.ok]
    L = []
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    total_defs = sum(r.counts["funcs"] + r.counts["classes"] + r.counts["methods"] for r in ok)
    total_calls = sum(r.counts["calls"] for r in ok)
    py_n = sum(1 for r in ok if r.lang == "py")
    js_n = sum(1 for r in ok if r.lang == "js")
    rs_n = sum(1 for r in ok if r.lang == "rs")
    L.append(f"# CODEMAP -- {repo}")
    L.append("")
    L.append(f"_Generated {now} by `tools/codemap_scanner.py` -- single-pass AST, "
             f"stdlib only._")
    L.append("")
    L.append(_table(
        ["metric", "value"],
        [
            ("files scanned", f"{len(records)}"),
            ("parsed ok", f"{len(ok)}"),
            ("parse failures", f"{len(failed)}"),
            ("python / js / rust files", f"{py_n} / {js_n} / {rs_n}"),
            ("top-level defs", sum(len(r.top_defs) for r in ok)),
            ("total defs (f/c/m)", total_defs),
            ("call sites", total_calls),
            ("resolved call sites", total_calls - linked["unresolved"]),
            ("unresolved call sites", linked["unresolved"]),
            ("import edges", sum(len(v) for v in linked["import_edges"].values())),
            ("cross-module call edges", len(linked["xmod_edges"])),
            ("distinct modules", len(linked["local_modules"])),
        ]))
    L.append("")

    if failed:
        L.append("## 0. Parse failures")
        L.append("")
        for r in failed:
            L.append(f"- `{r.rel}` -- {r.error}")
        L.append("")

    # 1. cross-module dependency map
    L.append("## 1. Cross-module dependency map")
    L.append("")
    fi = linked["fan_in"]
    hubs = sorted(fi.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    L.append("### 1.1 Hubs -- most depended-upon (by fan-in)")
    L.append("")
    if hubs:
        rows = []
        for m, srcs in hubs[: args.top]:
            rows.append((m, len(srcs), ", ".join(sorted(srcs)[:12])
                         + (" ..." if len(srcs) > 12 else "")))
        L.append(_table(["module", "fan-in", "importers"], rows))
    else:
        L.append("(none)")
    L.append("")

    fo = sorted(linked["import_edges"].items(),
                key=lambda kv: (-len(kv[1]), kv[0]))
    L.append("### 1.2 Drivers -- heaviest dependencies (by fan-out)")
    L.append("")
    if fo:
        rows = []
        for m, dsts in fo[: args.top]:
            deps = ", ".join(sorted(dsts))
            rows.append((m, len(dsts), deps[:200] + (" ..." if len(deps) > 200 else "")))
        L.append(_table(["module", "fan-out", "depends-on"], rows))
    else:
        L.append("(none)")
    L.append("")

    L.append("### 1.3 All import edges (src -> local deps)")
    L.append("")
    for m in sorted(linked["import_edges"], key=lambda x: (-len(linked["import_edges"][x]), x)):
        dsts = linked["import_edges"][m]
        L.append(f"- `{m}` -> {', '.join(sorted(dsts))}")
    L.append("")

    L.append("### 1.4 Cross-module call edges (top, by frequency)")
    L.append("")
    if linked["xmod_edges"]:
        rows = []
        for (src, dst), n in linked["xmod_edges"].most_common(args.top * 2):
            rows.append((src, dst, n))
        L.append(_table(["caller", "callee-module", "calls"], rows))
    else:
        L.append("(none)")
    L.append("")

    # 2. call hotspots
    L.append("## 2. Call hotspots")
    L.append("")
    L.append("### 2.1 Most-called functions/classes (by call-site count)")
    L.append("")
    if linked["call_targets"]:
        # index definitions for location
        loc = {}
        for r in ok:
            for d in r.top_defs:
                loc[(r.module, d["name"])] = d["line"]
        rows = []
        for (m, name), n in linked["call_targets"].most_common(args.top * 2):
            ln = loc.get((m, name))
            rows.append((name, m, n, f"{m}.py:{ln}" if ln else f"{m} (undef/external)"))
        L.append(_table(["name", "module", "calls", "defined@"], rows))
    else:
        L.append("(none)")
    L.append("")

    L.append("### 2.2 Modules by incoming calls (hot targets)")
    L.append("")
    inc = sorted(linked["incoming_calls"].items(), key=lambda kv: (-kv[1], kv[0]))
    if inc:
        L.append(_table(["module", "incoming calls"],
                        [(m, n) for m, n in inc[: args.top * 2]]))
    else:
        L.append("(none)")
    L.append("")

    # 3. per-module map
    L.append("## 3. Per-module map")
    L.append("")
    ordered = sorted(ok, key=lambda r: (-len(r.top_defs), r.module))
    for r in ordered:
        fan_in_n = len(linked["fan_in"].get(r.module, ()))
        fan_out_n = len(linked["import_edges"].get(r.module, ()))
        L.append(f"### `{r.module}` -- `{r.rel}`")
        L.append("")
        if r.lang == "py":
            L.append(f"_LOC~{r.line_count} · "
                     f"funcs {r.counts['funcs']} · classes {r.counts['classes']} · "
                     f"methods {r.counts['methods']} · lambdas {r.counts['lambdas']} · "
                     f"calls {r.counts['calls']} · fan-in {fan_in_n} · fan-out {fan_out_n}_")
        else:
            L.append(f"_LOC~{r.line_count} · {r.lang} · "
                     f"funcs {r.counts['funcs']} · types {r.counts['classes']} · "
                     f"imports {len(r.import_roots)} · "
                     f"fan-in {fan_in_n} · fan-out {fan_out_n}_")
        L.append("")
        defs = sorted(r.top_defs, key=lambda d: d["line"])
        shown = defs[: args.max_defs]
        for d in shown:
            if r.lang != "py":
                # JS / Rust: label each symbol by its regex-extracted kind.
                kind = d.get("kind") or ("class" if d["is_class"] else "func")
                if d["is_class"]:
                    L.append(f"- **{kind} {d['name']}** @L{d['line']}")
                else:
                    L.append(f"- {kind} {d['sig']} @L{d['line']}".rstrip())
            elif d["is_class"]:
                base = f"`{d['sig']}`" if d["sig"] else ""
                L.append(f"- **class {d['name']}** @L{d['line']} {base}".rstrip())
                if d["doc"]:
                    L.append(f"    _{d['doc']}_")
            else:
                tail = f"  _{d['doc']}_ " if d["doc"] else ""
                L.append(f"- {d['sig']} @L{d['line']}{tail}".rstrip())
        if len(defs) > args.max_defs:
            L.append(f"- _... +{len(defs) - args.max_defs} more top-level defs (use --max-defs)_")
        if r.lang != "py" and r.import_roots:
            specs = sorted(r.import_roots)
            shown_specs = specs[: args.max_defs]
            L.append("")
            L.append("_imports:_ " + ", ".join(f"`{s}`" for s in shown_specs)
                     + (" ..." if len(specs) > len(shown_specs) else ""))
        L.append("")

    L.append("---")
    L.append(f"_End of map. {len(ok)} modules, {total_defs} definitions, "
             f"{total_calls} call sites._")
    return "\n".join(L)


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description="Single-pass AST codebase mapper.")
    ap.add_argument("root", nargs="?", default=".", help="repo root to scan")
    ap.add_argument("--out", default=None, help="output markdown path "
                       "(default: <root>/CODEMAP.md or ./CODEMAP.md)")
    ap.add_argument("--json", default=None, help="optional JSON sidecar path")
    ap.add_argument("--max-defs", type=int, default=150,
                    help="cap top-level defs listed per module (default 150)")
    ap.add_argument("--top", type=int, default=30,
                    help="rows shown in hotspot tables (default 30)")
    ap.add_argument("--exclude", action="append", default=[],
                    help="extra directory names to prune (repeatable)")
    ap.add_argument("--include-secrets", action="store_true",
                    help="do NOT skip secret-named files (DANGEROUS)")
    args = ap.parse_args(argv)

    exclude_dirs = set(DEFAULT_EXCLUDE_DIRS) | set(args.exclude)
    t0 = time.time()
    files = collect_files(args.root, exclude_dirs)
    if args.include_secrets:
        pass  # already included; flag is a no-op guard documented in --help
    else:
        files = [p for p in files if not is_secret_path(p[1])]

    # A src/ layout (packages under src/, no src/__init__.py) means imports use
    # the package name without the src/ prefix; strip it from module ids so
    # import edges resolve.
    src_root = detect_src_root(args.root, [rel for _f, rel, _l in files])

    records = []
    for full, rel, lang in files:
        module = module_name(rel, src_root)
        package = package_for(rel, src_root) if lang == "py" else ""
        rec = ModuleRecord(rel, module, package, lang)
        if lang == "py":
            tree, err = parse_file(full)
            if tree is None:
                rec.error = err
                records.append(rec)
                continue
            rec.ok = True
            try:
                scan_module(tree, rec)
            except Exception as exc:  # never let one file kill the map
                rec.ok = False
                rec.error = f"scan error: {type(exc).__name__}: {exc}"
        else:
            rec.ok = True
            try:
                with open(full, "r", encoding="utf-8", errors="replace") as fh:
                    scan_text(rel, fh.read(), lang, rec)
            except Exception as exc:  # never let one file kill the map
                rec.ok = False
                rec.error = f"scan error: {type(exc).__name__}: {exc}"
        records.append(rec)

    linked = link(records, args, src_root)
    text = render(args.root, records, linked, args)

    out = args.out or os.path.join(args.root, "CODEMAP.md")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.write("\n")

    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({
                "generated": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "root": args.root,
                "files": len(records),
                "failures": [(r.rel, r.error) for r in records if not r.ok],
                "import_edges": {k: sorted(v) for k, v in linked["import_edges"].items()},
                "call_targets": dict(linked["call_targets"].most_common()),
            }, fh, indent=2)

    ok = sum(1 for r in records if r.ok)
    py_n = sum(1 for r in records if r.ok and r.lang == "py")
    js_n = sum(1 for r in records if r.ok and r.lang == "js")
    rs_n = sum(1 for r in records if r.ok and r.lang == "rs")
    print(f"codemap: {ok}/{len(records)} parsed ({py_n} py, {js_n} js, {rs_n} rs), "
          f"{sum(r.counts['calls'] for r in records if r.ok)} call sites, "
          f"{sum(len(v) for v in linked['import_edges'].values())} import edges "
          f"-> {out}  ({time.time() - t0:.1f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
