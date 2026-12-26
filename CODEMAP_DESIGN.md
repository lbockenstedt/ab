# CODEMAP_DESIGN — single-pass AST codebase mapper

Design, results, and an honest opinion on `tools/codemap_scanner.py` and the
map it produced for the AppBuilder (`ab`) repo (`tools/CODEMAP.md`).

---

## 1. Goal

A fast way to understand a large Python repo **without reading every file**:
one consolidated document that records every function/class **definition**,
every **call site**, and the **cross-module relationships** (imports +
cross-module calls) between them. Stdlib-only, single-pass, zero third-party
deps — it should run anywhere a Python interpreter does.

The existing GitHub codebase-mapping tools (e.g. the `astroid`/`pyan`
family) are a useful reference for *what* a code map is, but this was built
from scratch on top of the stdlib `ast` module — **no code ported**.

---

## 2. Approach

### 2.1 "Single-pass" means *one parse per file*

The meaningful efficiency property of a single-pass scanner is that each
source file is **read and parsed exactly once**. The scanner does that:
`os.walk` → `open` → `ast.parse` → a single recursive `ast.iter_child_nodes`
walk per module, collecting definitions, call sites, and imports into one
`ModuleRecord` in one traversal.

Cross-module **linking** is deliberately *not* a second parse. After every
file is parsed, a join phase operates over the in-memory symbol tables
(import aliases, top-level name sets, per-module call descriptors) to resolve
call sites to definitions and to build the dependency edges. No source is
re-read. This is the standard "parse once, join after" pattern; it keeps the
per-file cost O(nodes) and makes cross-module resolution possible without
holding every tree simultaneously in a single pass.

### 2.2 What one walk captures

For each module the walk records:

- **Definitions** — every top-level `FunctionDef` / `AsyncFunctionDef` /
  `ClassDef` with a compact signature (built from `ast.arguments`,
  unparse of annotations/defaults), source line, and first-line docstring.
  Nested defs are counted (`funcs` / `classes` / `methods` / `lambdas`).
- **Call sites** — every `ast.Call`, stored as a *raw descriptor*
  (`bare: name`, `attr: root + [attr path]`, or `other`) and **resolved
  after the walk**, when the full top-level name set and import-alias map
  exist. Resolution yields one of:
  - **intra-module self-call** (`foo()` where `foo` is top-level here),
  - **cross-module call** (`X.foo()` / `X()` where `X` is an import binding
    that resolves to a *local* module), or
  - **unresolved** (dynamic dispatch, external libs, string/`getattr` calls).
- **Import edges** — every `import` / `from … import`, resolved to the
  longest local-module prefix, so `from config_store import x` and
  `import main` both become an edge `this → config_store` / `this → main`.

### 2.3 The map document

`CODEMAP.md` is laid out so the *architecture reads first*, detail second:

1. **Summary metrics** — files, parse failures, defs, call sites, resolved
   vs. unresolved, import edges, cross-module call edges.
2. **Cross-module dependency map** — fan-in hubs (most depended-upon),
   fan-out drivers (heaviest importers), every import edge, and the top
   cross-module call edges by frequency.
3. **Call hotspots** — most-called functions/classes by call-site count,
   with `file:line`, and modules ranked by incoming calls.
4. **Per-module map** — every module's top-level defs (signature + line +
   doc head), capped per module by `--max-defs`, ordered by size.

An optional `--json` sidecar emits the raw edges for tooling.

---

## 3. Results on `ab`

```
378/378 files parsed, 0 failures   50,452 call sites   666 import edges   1.4s
5,396 top-level defs · 7,553 total defs · 3,799 distinct modules
```

The map immediately reveals the architecture, which is the whole point:

- **`main` is the hub** — fan-in 77 (most-imported module), and the hottest
  *call target* (246 incoming calls), with cross-module call edges like
  `routes → main` (54) and `workers → main` (40). `main` is the
  re-export aggregator: `from main import (…)` pulls `config_store` /
  `llm_client` / `app_state` names into every module's namespace.
- **`fix_engine` and `routes` are the drivers** — fan-out 23 and 32; they
  fan out to nearly the whole system. `pr_review` (fan-out 36) is the
  single heaviest consumer.
- **Core tier** by fan-in: `model_selection` (33), `pr_remediate` (29),
  `fix_engine` (28), `app_state` (27), `llm_client` (25), `config_store`
  (24), `github_ops` (20), `model_registry` (19). This is the load-bearing
  core; touching any of them ripples widely.
- **`submission_store.SubmissionStore`** is a 35-method persistence class —
  a single high-cohesion blob the per-module section flags at a glance.

This is exactly the "understand the codebase fast" win: the top ~15 lines of
§1.1 tell you where the coupling concentrates before you open a single file.

---

## 4. Limitations (and why they're acceptable for v1)

- **Unresolved calls (~24% of 50k).** Calls through dynamic dispatch,
  `getattr`, string-callables, and third-party libs (`os`, `json`,
  `requests`, `github`) can't be resolved statically and are bucketed as
  "unresolved" rather than guessed. This is a *feature*: we don't fabricate
  edges we can't prove. The resolved fraction is high enough (38k) that the
  hotspots are still accurate.
- **Re-export blindness.** `main` re-exports names from `config_store` /
  `llm_client`, so a call like `load_config()` resolves to "defined in
  `main`" but `load_config` is *not* a top-level def of `main` → shown as
  `undef/external`. The scanner tracks import *edges* but not name-level
  re-export provenance. The dependency edge is still correct; only the
  `defined@` pointer is approximate for re-exported names.
- **No type resolution.** `obj.method()` where `obj`'s type is dynamic
  (a factory return, a loop variable, an injected client) can't be linked to
  a method definition. We resolve only when the receiver is a bare
  import-bound name or a top-level local.
- **LOC is approximate** (`max(lineno)` of the tree, not a line count) —
  good enough for relative sizing, not for exact budgets.
- **Cosmetic:** docstrings that themselves start with `_` (e.g. "see
  `_foo`") render with a doubled underscore inside the italic wrapper.
- **Scope:** flat-repo import resolution is solid (this repo is flat);
  relative imports (`from . import x`) get best-effort package resolution.

---

## 5. Opinion

**The AST-over-source approach is the right one, and single-pass is the
right constraint — but the value is in the *join*, not the parse.** The
parse is trivial and free (1.4s for 378 files, including a 477 KB monster);
the interesting engineering is the cross-module resolution, and the
honest "unresolved bucket" is what keeps the map trustworthy. A map that
resolves 100% of calls by guessing would be *more wrong*, not more right —
the unresolved count is a quality signal, not a failure.

For a repo this size, **fan-in hubs + fan-out drivers are the two tables
that earn their keep**: they compress 378 files into ~10 lines of "where
does coupling concentrate," which is the single most useful thing for
onboarding or for deciding what a change will ripple through. The per-module
def listing is the second-most useful — a signature + docstring head per
top-level function is a better map than reading the bodies.

**Don't over-engineer this.** The temptation is full call-graph resolution
with type inference (à la pyan/jedi). For a "fast map," that's the wrong
trade: it's slow, fragile, and the extra precision rarely changes what the
hub/driver tables already tell you. The stdlib AST version is fast,
deterministic, secret-safe, and portable — the properties that matter for a
tool you run in CI or on a laptop.

---

## 6. Next steps (ranked, cheap first)

1. **Re-export provenance** — record `from M import N` as `main.N → M.N`
   so `defined@` points to the true definition. Small change to the alias
   table; closes the biggest current blind spot.
2. **Reverse call index** — `who calls X` per definition (callers list),
   making §2.1 navigable both directions. Already have the data.
3. **Cycle detection** on the import-edge graph (the `fix_engine` ↔
   `pr_review` ↔ `pr_remediate` cluster looks cycle-prone) — flag
   circular dependencies, a real maintainability signal.
4. **Diff-aware map** — run on `git diff` to show which defs/edges a change
   touches; pair with the PR auto-fix loop.
5. **Interactive output** — emit a Mermaid/GraphViz dependency graph for
   §1.1–1.4 instead of (or alongside) the tables.
6. **Watch mode** — `--watch` re-scans on change for a live map.
7. **Per-file JSON + HTML** sidecar for tooling/UI consumption.

---

## 7. Security notes

- The scanner **only reads `*.py` files** and **refuses any path whose name
  matches a secret pattern** (`.env*`, `*.json` secret stores, `*.key`,
  `admin_ops_token`, etc.), in sync with the workspace secret-protection
  list.
- It **emits only identifiers, compact signatures, and first-line
  docstrings** — never variable *values*. Verified: `CODEMAP.md` contains
  no secret values; the only matches for secret-ish terms are module names,
  parameter names, and the code's own docstring text (e.g. a docstring that
  says a function reads "providers.json" — the *path*, not the *contents*).
- Stdlib-only, no network, no subprocess.

## 8. Usage

```
python3 tools/codemap_scanner.py [ROOT] [--out OUT] [--json PATH]
                                  [--max-defs N] [--top N]
                                  [--exclude DIR ...]
# regenerate the ab map:
python3 tools/codemap_scanner.py . --out tools/CODEMAP.md --max-defs 120 --top 30
```
