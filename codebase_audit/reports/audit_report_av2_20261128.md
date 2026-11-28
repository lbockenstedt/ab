# Attack Vector 2 Security Audit Report

- **Generated:** 2026-11-28T13:46:57.171544
- **Model:** `qwen3.8-27b-mlx-256k-auto` (Local GPU Ollama - $0 Cost)
- **Total Slices Audited:** 33
- **Clean Slices:** 27
- **Flagged Slices:** 6
- **Total Findings:** 7

## Summary of Findings

| Severity | Repo | File & Lines | Title |
| :--- | :--- | :--- | :--- |
| **HIGH** | `lm` | `agent/src/agent_spoke.py:1189-1205` | Arbitrary File Creation Without Path Sandbox in Root-Running Agent (Vector 2.3) |
| **HIGH** | `lm` | `core/src/os_update.py:509-513` | Unvalidated svc_user interpolation into sudoers rule enables privilege escalation via newline injection |
| **MEDIUM** | `lm` | `core/src/hub_cert_distribution.py:530-548` | Unsanitized file path in root-context WRITE_FILE primitive lacks directory sandboxing |
| **LOW** | `lm` | `core/src/hub_cert_distribution.py:596-597` | allow_shell=True with f-string interpolation in hub-self restart command |
| **HIGH** | `fs` | `app/database.py:268-275` | SQL Injection via Unsanitized Dynamic Column Names in update_run() |
| **CRITICAL** | `fs` | `app/database.py:342-347` | SQL Injection via Unsanitized Dynamic Column Names in insert_policy |
| **CRITICAL** | `id` | `src/security/auth.py:13-17` | Hardcoded Fallback HMAC Secret Enables Trivial Session Token Forgery (Authentication Bypass) |

## Detailed Finding Breakdown

### 1. [HIGH] Arbitrary File Creation Without Path Sandbox in Root-Running Agent (Vector 2.3)

- **Repository:** `lm`
- **Location:** `agent/src/agent_spoke.py:1189-1205`
- **Function:** `_publish_new_file`

**Vulnerability Rationale:**
The `_publish_new_file` primitive accepts a fully caller-controlled `target: Path` and writes arbitrary `content: bytes` to that location with no directory sandboxing, no `os.path.realpath()` canonicalization check, and no whitelist of permitted staging directories. Because the agent runs as ROOT on managed nodes, any code path that forwards an untrusted or peer-supplied path (e.g., a device ID embedded in a filename, a policy payload specifying a config location, or a spoke-to-hub message) can cause the creation of new files at arbitrary locations such as `/etc/cron.d/<attacker>`, `/etc/systemd/system/<unit>.service`, `/etc/sudoers.d/<entry>`, or `/root/.ssh/authorized_keys` (when the file does not yet exist). The `os.link` + `FileExistsError` guard prevents overwriting pre-existing files, but it does NOT prevent creation of new entries in world-writable-as-root directories like `/etc/cron.d/` or `/etc/systemd/system/`, which is sufficient for full privilege escalation and persistence. An attacker who can influence the `target` argument (directly or via a message-payload field that is concatenated into a path) achieves arbitrary code execution on the next cron tick or systemd reload.

**Source Snippet:**
```python
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        # Publish it in one step, never over an existing entry.
        try:
            os.link(tmp, target)
```

**Recommended Remediation:**
Enforce a strict directory sandbox before any I/O: (1) Canonicalize with `real_target = target.resolve()` and verify it falls within an allow-listed staging root (e.g., `/var/lib/lm/staging/`, `/etc/systemd/system/lm-managed/`) using `Path.is_relative_to()` or a prefix check on the resolved path. (2) Reject any `target` whose resolved parent is outside the allow-list, raising a security exception and logging the attempt. (3) Additionally validate that no symlink components exist in the resolved path (`os.path.realpath(target) == target.resolve()`) to prevent TOCTOU symlink swaps. (4) If the function must support multiple legitimate directories, pass an explicit `allowed_roots: list[Path]` parameter rather than trusting the caller's `target` blindly.

---

### 2. [HIGH] Unvalidated svc_user interpolation into sudoers rule enables privilege escalation via newline injection

- **Repository:** `lm`
- **Location:** `core/src/os_update.py:509-513`
- **Function:** `_install_script`

**Vulnerability Rationale:**
The `svc_user` parameter is interpolated directly into a sudoers rule string without any validation (no regex, no `pwd.getpwnam()` check, no character whitelist). The resulting rule is then written to `/etc/sudoers.d/` via an echo redirect. Because the agent runs as ROOT on managed nodes in a hub-and-spoke architecture, if `svc_user` can be influenced by upstream messaging (e.g., a compromised or malicious spoke/hub node), an attacker can inject arbitrary sudoers entries. Specifically: (1) A newline character in `svc_user` breaks out of the single-line context — since `shlex.quote()` wraps the entire rule in single quotes and bash treats single-quoted strings as spanning multiple lines, the injected content is written verbatim into the sudoers file as additional rules. For example, `svc_user='*\nroot ALL=(ALL) NOPASSWD: /bin/bash'` produces a two-line sudoers entry granting any user passwordless root shell access. (2) Even without newlines, setting `svc_user='*'` grants all users passwordless execution of HELPER. The subsequent `visudo -cf` check validates syntax but does NOT restrict which users or commands are permitted — it only ensures the file is parseable. This constitutes a direct path to arbitrary privilege escalation on every managed node.

**Source Snippet:**
```python
rule = f"{svc_user} ALL=(ALL) NOPASSWD: {HELPER} *"
...
f"echo {shlex.quote(rule)} > {SUDOERS_FILE}.new",
```

**Recommended Remediation:**
Validate `svc_user` strictly before interpolation: (1) Require it to match a strict username regex (`^[a-z_][a-z0-9_-]{0,31}$`) AND verify existence via `pwd.getpwnam(svc_user)`; (2) Reject any value containing newlines, backslashes, or characters outside the POSIX username character set; (3) Additionally, after writing the sudoers file and before `mv`, run a semantic check that the file contains exactly one rule matching the expected pattern (`^<expected_user> ALL=\(ALL\) NOPASSWD: <HELPER> \*$`) rather than relying solely on `visudo -cf` syntax validation. Consider using `sudoers.d` drop-in files with restrictive naming and a post-install audit step.

---

### 3. [MEDIUM] Unsanitized file path in root-context WRITE_FILE primitive lacks directory sandboxing

- **Repository:** `lm`
- **Location:** `core/src/hub_cert_distribution.py:530-548`
- **Function:** `_hub_self_write`

**Vulnerability Rationale:**
The `_hub_self_write` method is a file-writing primitive that accepts an arbitrary `path` parameter and forwards it directly to both the loopback agent's `WRITE_FILE` RPC and a direct in-process `_atomic_write`, with NO directory sandboxing (no `os.path.realpath` containment check, no allowlist of permitted staging directories). Because the hub/agent runs as ROOT on managed nodes, any caller that constructs `path` from externally-influenced fields (e.g., cert domain names, module_type identifiers, or spoke-supplied target paths) could write to `/etc/cron.d/`, `/etc/sudoers.d/`, `/root/.ssh/authorized_keys`, or `/etc/shadow`. The function performs zero validation that the resolved real path remains within a permitted certificate directory (e.g., `/etc/ssl/certs/`). This is a defense-in-depth gap: even if current callers construct safe paths, a future code change or an attacker who can influence cert target metadata (domain/module_type/identifier fields visible in `_inflight_rr` at line ~503) could introduce path traversal (`../../etc/cron.d/pwn`) that reaches this primitive unvalidated.

**Source Snippet:**
```python
async def _hub_self_write(self, path: str, content: str, mode: int = 0o600) -> Tuple[bool, str]:
        ...
                resp = await hub_self.write_file(path, content, mode=mode)
                ...
            self._atomic_write(path, content, mode)
```

**Recommended Remediation:**
Add a mandatory directory-sandbox check at the top of `_hub_self_write`: resolve `path = os.path.realpath(path)` and verify it starts with an allowlisted prefix (e.g., `/etc/ssl/certs`, `/var/lib/lm/certs`). Reject any path that escapes the sandbox. Additionally, reject paths containing null bytes or symlink components (`os.readlink` check). Apply the same guard before both the agent RPC call and the direct `_atomic_write` fallback.

---

### 4. [LOW] allow_shell=True with f-string interpolation in hub-self restart command

- **Repository:** `lm`
- **Location:** `core/src/hub_cert_distribution.py:596-597`
- **Function:** `_hub_self_restart`

**Vulnerability Rationale:**
The restart command is constructed via f-string interpolation into a shell-executed string (`allow_shell=True`). While `_LM_SELF_RESTART` appears to be a module-level constant (likely `'lm-self-restart'`), the use of `allow_shell=True` combined with f-string interpolation creates a latent injection surface: if the constant were ever refactored to include a configurable or environment-derived component, shell metacharacters (`;`, `|`, `$()`, backticks) would be interpreted by `/bin/sh`. The direct fallback at line ~610 correctly uses `asyncio.create_subprocess_exec` (no shell), demonstrating the safe pattern. This is a defense-in-depth concern rather than an immediately exploitable vulnerability, but it violates the principle of least privilege for command execution in a root-context agent.

**Source Snippet:**
```python
resp = await hub_self.run_command(f"sudo -n {_LM_SELF_RESTART}",
                                                  allow_shell=True, timeout=10.0)
```

**Recommended Remediation:**
Replace the f-string + `allow_shell=True` call with a list-based invocation: `await hub_self.run_command(['sudo', '-n', _LM_SELF_RESTART], allow_shell=False, timeout=10.0)`. This eliminates shell interpretation entirely and matches the safe pattern already used in the direct fallback path.

---

### 5. [HIGH] SQL Injection via Unsanitized Dynamic Column Names in update_run()

- **Repository:** `fs`
- **Location:** `app/database.py:268-275`
- **Function:** `update_run`

**Vulnerability Rationale:**
The `updates` dictionary keys are interpolated directly into the SQL query string via an f-string (`f"{k} = ?"`) without any whitelist validation or sanitization. While the VALUES are correctly parameterized with `?` placeholders, the COLUMN NAMES are concatenated raw into the query text. An attacker who can influence the keys of the `updates` dict (e.g., through a deserialized API payload, message bus event, or configuration injection) can inject arbitrary SQL. Example: a key of `"status) = 1; DROP TABLE runs--"` produces `UPDATE runs SET status) = 1; DROP TABLE runs-- = ? WHERE id = ?`, enabling destructive DDL/DML. Even non-destructive payloads like `"(SELECT load_extension('/tmp/evil.so')) AS x"` can achieve arbitrary code execution on the root-running agent node. This violates Vector 2.4: dynamic column names interpolated without strict whitelist validation.

**Source Snippet:**
```python
set_clause = ", ".join([f"{k} = ?" for k in updates.keys()])
values = list(updates.values()) + [run_id]

self.execute(
    f"UPDATE runs SET {set_clause} WHERE id = ?",
    tuple(values)
)
```

**Recommended Remediation:**
Enforce a strict allowlist of permitted column names before interpolation. Define a module-level constant such as `ALLOWED_COLUMNS = {'status', 'total_duration_seconds', 'dedup_files_found', ...}` and validate every key in `updates` against it: `if not all(k in ALLOWED_COLUMNS for k in updates): raise ValueError('Invalid column name')`. Additionally, reject any key containing characters outside `[a-zA-Z0-9_]` as a defense-in-depth measure. Never interpolate untrusted identifiers into SQL strings; if dynamic columns are truly required, use a mapping from safe aliases to validated column names.

---

### 6. [CRITICAL] SQL Injection via Unsanitized Dynamic Column Names in insert_policy

- **Repository:** `fs`
- **Location:** `app/database.py:342-347`
- **Function:** `insert_policy`

**Vulnerability Rationale:**
The `policy_data` dictionary keys are interpolated directly into the SQL query string via an f-string (`{fields}`) without any whitelist validation or sanitization. While the VALUES placeholders use parameterized bindings (`?`), the column identifiers in the INSERT statement are constructed from attacker-controllable dictionary keys. An attacker who can influence the structure of `policy_data` (e.g., by injecting a malicious key such as `'name); DROP TABLE policies; --'` or `'x) SELECT * FROM sqlite_master INTO policy_dump; --'`) achieves arbitrary SQL injection into the query structure. Because the Lab Manager agent runs as ROOT on managed nodes, this allows an attacker to: (1) drop or exfiltrate all database tables including credential stores and policy definitions, (2) use SQLite's `ATTACH DATABASE` to write arbitrary files to the filesystem (e.g., `/etc/cron.d/`, `/root/.ssh/authorized_keys`), achieving full node compromise. The values are parameterized but the identifiers are not — a well-known blind spot in dynamic query construction.

**Source Snippet:**
```python
            fields = ", ".join(policy_data.keys())
            placeholders = ", ".join(["?" for _ in policy_data])

            self.execute(
                f"INSERT OR REPLACE INTO policies ({fields}) VALUES ({placeholders})",
```

**Recommended Remediation:**
Enforce a strict whitelist of allowed column names before constructing the query. Define a class-level constant such as `_ALLOWED_POLICY_COLUMNS = frozenset({'name', 'enabled', 'destinations', 'schedule', ...})` and validate: `validated_keys = [k for k in policy_data.keys() if k in self._ALLOWED_POLICY_COLUMNS]`. Raise a ValueError or reject the operation if any key is not in the allowlist. Additionally, sanitize each column name with a regex check (`re.match(r'^[a-zA-Z_][a-zA-Z0-9_]*$', col)`) as defense-in-depth. Never interpolate untrusted identifiers into SQL strings; always validate against a known schema.

---

### 7. [CRITICAL] Hardcoded Fallback HMAC Secret Enables Trivial Session Token Forgery (Authentication Bypass)

- **Repository:** `id`
- **Location:** `src/security/auth.py:13-17`
- **Function:** `_get_secret`

**Vulnerability Rationale:**
The _get_secret() function falls back to a hardcoded, publicly-known secret (b'fallback-secret-for-auth') whenever id_encryption.fernet._signing_key raises any exception (e.g., module not yet initialized, import error, race condition during startup). Because this fallback is embedded in source code, any attacker with repository access can compute valid HMAC-SHA256 signatures for arbitrary session tokens. An attacker crafts a token as base64url({"sub": 1, "exp": <far-future>}) + '.' + hmac_sha256(fallback_secret, payload_b64), achieving full authentication bypass as any user_id (including root/admin). This directly undermines the HMAC verification integrity referenced in Vector 2.1: if the signing key is predictable, all downstream frame/payload validation that relies on token authenticity is defeated. The broad 'except Exception' catch-all ensures this path is reachable under virtually any transient failure of the encryption subsystem.

**Source Snippet:**
```python
def _get_secret() -> bytes:
    """Retrieve secret key from encryption for HMAC."""
    try:
        return id_encryption.fernet._signing_key
    except Exception:
        return b"fallback-secret-for-auth"
```

**Recommended Remediation:**
Remove the hardcoded fallback entirely. If id_encryption.fernet._signing_key is unavailable, raise a fatal error or return None and cause all authentication to fail closed (deny-by-default). Example: 'def _get_secret() -> bytes:\n    try:\n        return id_encryption.fernet._signing_key\n    except Exception as e:\n        logger.critical(f"HMAC secret unavailable, denying auth: {e}")\n        raise AuthenticationUnavailableError(e)'. Additionally, load the signing key from a hardware-backed KMS or sealed file with restrictive permissions (0600), and never embed secrets in source control.

---

