"""Codified registry of all 16 repeatable Attack Scenarios.

Includes Attack Vector 1 (lateral pivot, zombie sockets, mTLS bypass, HMAC fallback)
and Attack Vector 2 (framing, partial packets, command injection, path traversal, SQLi).
"""

from dataclasses import dataclass
from typing import List


@dataclass
class AttackScenario:
    scenario_id: str
    vector_id: str
    title: str
    adversary_goal: str
    attack_mechanic: str
    defensive_invariant: str
    target_files: str
    test_command: str
    status: str


ALL_SCENARIOS: List[AttackScenario] = [
    # Vector 1 Scenarios
    AttackScenario(
        scenario_id="AV-1.1",
        vector_id="AV-1",
        title="Cross-Spoke Lateral Relaying",
        adversary_goal="Pivot laterally through hub to execute actions on peer spokes",
        attack_mechanic="Spoke emits command payload targeting another spoke ID",
        defensive_invariant="Asymmetric Channel Invariant: Spokes are strictly telemetry producers and command consumers; no spoke-to-spoke routing",
        target_files="lm/core/src/main.py:7701-8165",
        test_command="pytest lm/core/tests/test_agent_relay_cs_nondeadlocking.py",
        status="VERIFIED_SAFE"
    ),
    AttackScenario(
        scenario_id="AV-1.2",
        vector_id="AV-1",
        title="Stale / Revoked Key Zombie Socket Persistence",
        adversary_goal="Maintain active control after certificate or token revocation",
        attack_mechanic="Attacker keeps established WebSocket alive across cert revocation",
        defensive_invariant="Active Session Invalidation: Revoking certificate in vault actively closes live WebSocket with code 4403",
        target_files="lm/core/src/main.py:9176",
        test_command="pytest lm/core/tests/test_mtls_enforcement.py -k test_revoke_spoke_mtls_cert_actively_severs_live_socket",
        status="REMEDIATED"
    ),
    AttackScenario(
        scenario_id="AV-1.3",
        vector_id="AV-1",
        title="Fail-Open mTLS Enrollment Exhaustion Bypass",
        adversary_goal="Bypass mTLS authentication to gain unauthorized operational access",
        attack_mechanic="Spoke exhausts _MTLS_ENROLL_MAX attempts to trigger fail-open ok verdict",
        defensive_invariant="Fail-Closed Invariant: Enrollment exhaustion returns (reject, enroll-exhausted) with code 4401",
        target_files="lm/core/src/hub_mtls_enforcement.py:293-296",
        test_command="pytest lm/core/tests/test_mtls_enforcement.py -k test_enrollment_exhaustion",
        status="REMEDIATED"
    ),
    AttackScenario(
        scenario_id="AV-1.4",
        vector_id="AV-1",
        title="Empty-Key HMAC Signer Fallback",
        adversary_goal="Forge valid message frame signatures without valid secrets",
        attack_mechanic="MessageSigner accepts empty string secrets to forge HMAC signatures",
        defensive_invariant="Cryptographic Secret Invariant: MessageSigner strictly refuses empty or missing secrets",
        target_files="lm/core/src/security/signer.py:96-150",
        test_command="pytest lm/core/tests/test_mtls_enforcement.py -k test_signer_refuses_empty_secret",
        status="REMEDIATED"
    ),
    AttackScenario(
        scenario_id="AV-1.5",
        vector_id="AV-1",
        title="VNC & Serial Console Session Hijacking",
        adversary_goal="Intercept or inject into interactive VM / serial console streams",
        attack_mechanic="Attacker injects keystrokes or snoops graphical console frames",
        defensive_invariant="Strict Session Ownership: _relay_session_owner_ok verifies operator token before relaying frames",
        target_files="lm/core/src/main.py:6321-6365",
        test_command="pytest lm/core/tests/test_agent_ws_proxy.py",
        status="VERIFIED_SAFE"
    ),

    # Vector 2 Scenarios
    AttackScenario(
        scenario_id="AV-2.1",
        vector_id="AV-2",
        title="Truncated Frame & Malformed Envelope Stream Reassembly",
        adversary_goal="Cause parser desynchronization or unhandled exceptions on partial packets",
        attack_mechanic="Streaming incomplete JSON frames or split signatures without termination",
        defensive_invariant="Atomic Frame Parse: Corrupt or truncated frames drop immediately without modifying state",
        target_files="lm/core/src/messaging/control_plane.py:3840-3910",
        test_command="pytest codebase_audit/boundary_tests/ -k test_decode_frame_truncated_or_empty",
        status="VERIFIED_SAFE"
    ),
    AttackScenario(
        scenario_id="AV-2.2",
        vector_id="AV-2",
        title="Unsigned Non-Heartbeat Payload Injection",
        adversary_goal="Inject unauthorized commands without HMAC session signatures",
        attack_mechanic="Sending unsigned SPOKE_UPDATE or RUN_COMMAND envelopes post-handshake",
        defensive_invariant="HMAC Session Gating: Only keepalive HEARTBEAT frames are accepted unsigned",
        target_files="lm/core/src/messaging/control_plane.py:3867-3880",
        test_command="pytest codebase_audit/boundary_tests/ -k test_decode_frame_unsigned_injection_blocked",
        status="VERIFIED_SAFE"
    ),
    AttackScenario(
        scenario_id="AV-2.3",
        vector_id="AV-2",
        title="Shell Metacharacter Rejection in Diagnostic Command Runner",
        adversary_goal="Execute arbitrary shell commands via chaining or substitution",
        attack_mechanic="Injecting shell metacharacters (; | & ` $ etc.) into diagnostic commands",
        defensive_invariant="Allowlist Metacharacter Sanitizer: _check_allowlisted rejects all shell metacharacters",
        target_files="lm/core/src/command_runner.py:41-64",
        test_command="pytest codebase_audit/boundary_tests/ -k test_command_runner_blocks_all_shell_metacharacters",
        status="VERIFIED_SAFE"
    ),
    AttackScenario(
        scenario_id="AV-2.4",
        vector_id="AV-2",
        title="Disallowed Binary Execution via Diagnostic Allowlist",
        adversary_goal="Launch unauthorized shell interpreters or downloaders",
        attack_mechanic="Requesting binaries like bash, sh, python3, curl, wget, sudo in allowlist mode",
        defensive_invariant="Curated Binary Allowlist: Only non-executing diagnostic tools in ALLOWED_BINARIES",
        target_files="lm/core/src/command_runner.py:31-40",
        test_command="pytest codebase_audit/boundary_tests/ -k test_command_runner_blocks_disallowed_binaries",
        status="VERIFIED_SAFE"
    ),
    AttackScenario(
        scenario_id="AV-2.5",
        vector_id="AV-2",
        title="OS Update Package & Username Parameter Injection",
        adversary_goal="Inject shell commands into root apt-get or su/sudo upgrade execution",
        attack_mechanic="Passing package names or usernames containing shell metacharacters",
        defensive_invariant="Strict Input Regex Validation: _PKG_RE and _USER_RE enforce alphanumeric whitelists",
        target_files="lm/core/src/os_update.py:361-364,550",
        test_command="pytest codebase_audit/boundary_tests/ -k test_os_update_pkg_regex_rejects_injection",
        status="VERIFIED_SAFE"
    ),
    AttackScenario(
        scenario_id="AV-2.6",
        vector_id="AV-2",
        title="JSON Deep Recursion Bomb Denial of Service",
        adversary_goal="Crash agent receiver loops via unhandled RecursionError in json.loads",
        attack_mechanic="Streaming 1000-level nested JSON objects to handlers catching only JSONDecodeError",
        defensive_invariant="Safe Exception Catching & Depth Bounds: Catch Exception or enforce recursion depth limit",
        target_files="lm/core/src/messaging/agent_hosting.py:1222",
        test_command="pytest codebase_audit/boundary_tests/ -k test_json_recursion_bomb_handling",
        status="IN_FLIGHT"
    ),
    AttackScenario(
        scenario_id="AV-2.7",
        vector_id="AV-2",
        title="Diagnostic Allowlist Option Injection Escape (Git external diff/pager)",
        adversary_goal="Achieve arbitrary command execution through allowlisted binary option flags",
        attack_mechanic="Calling git -c diff.external=whoami diff without shell metacharacters",
        defensive_invariant="Option Hardening: Diagnostic allowlist must restrict option flags on binaries like git",
        target_files="lm/core/src/command_runner.py:31-64",
        test_command="pytest codebase_audit/boundary_tests/ -k test_git_config_option_injection_gap",
        status="IN_FLIGHT"
    ),
    AttackScenario(
        scenario_id="AV-2.8",
        vector_id="AV-2",
        title="Root File Writer Unsandboxed Directory Traversal & Overwrite",
        adversary_goal="Overwrite critical root system files (/etc/cron*, /etc/sudoers.d, /root/.ssh)",
        attack_mechanic="Supplying arbitrary path in write_local_file from agent message",
        defensive_invariant="Path Sandboxing: write_local_file must resolve realpath and enforce permitted staging dirs",
        target_files="lm/agent/src/command_runner.py:125-160",
        test_command="pytest codebase_audit/boundary_tests/ -k test_write_local_file_path_behavior",
        status="IN_FLIGHT"
    ),
    AttackScenario(
        scenario_id="AV-2.9",
        vector_id="AV-2",
        title="Ingested Telemetry Second-Order SQL Injection via Dynamic Column Names",
        adversary_goal="Execute arbitrary SQL queries via untrusted telemetry dictionary keys",
        attack_mechanic="Supplying SQL injection strings in policy or device dictionary keys interpolated into SQL",
        defensive_invariant="100% Parameterized Query Bindings: Table and column names strictly whitelisted",
        target_files="fs/app/database.py:84-89",
        test_command="pytest fs/tests/ -k test_database",
        status="IN_FLIGHT"
    ),
    AttackScenario(
        scenario_id="AV-2.10",
        vector_id="AV-2",
        title="Ingested Payload Null-Byte Smuggling",
        adversary_goal="Bypass string validation or create path confusion via embedded null bytes",
        attack_mechanic="Passing embedded \\x00 in device IDs, package names, or file paths",
        defensive_invariant="Null Byte Rejection: POSIX/Python null byte validation fails closed on \\x00",
        target_files="lm/agent/src/command_runner.py, lm/core/src/os_update.py",
        test_command="pytest codebase_audit/boundary_tests/ -k test_null_byte_smuggling",
        status="VERIFIED_SAFE"
    ),
    AttackScenario(
        scenario_id="AV-2.11",
        vector_id="AV-2",
        title="Asynchronous Request Correlation ID Collision & In-Flight Hijacking",
        adversary_goal="Spoof command results or cancel waiting admin tasks prematurely",
        attack_mechanic="Injecting forged COMMAND_RESULT frames matching in-flight correlation_id tokens",
        defensive_invariant="Correlation Context Validation: COMMAND_RESULT frames strictly bound to authenticated sender",
        target_files="lm/core/src/messaging/control_plane.py:2420-2450",
        test_command="pytest lm/core/tests/test_agent_send_to_agent_correlation.py",
        status="IN_FLIGHT"
    ),
]
