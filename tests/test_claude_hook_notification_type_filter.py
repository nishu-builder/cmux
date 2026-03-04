#!/usr/bin/env python3
"""
Test that claude-hook notification only sets "Needs input" for input-requiring
notification types (permission_prompt, idle_prompt, elicitation_dialog) and
preserves existing status for other types (e.g. auth_success).
"""

from __future__ import annotations

import os
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cmux import cmux, cmuxError
from claude_hook_helpers import resolve_cmux_cli, run_claude_hook


def get_status(client: cmux, tab_id: str, key: str = "claude_code") -> str | None:
    lines = client.list_meta(tab=tab_id).splitlines()
    for line in lines:
        if line.startswith(f"{key}="):
            parts = line.split("=", 1)
            if len(parts) == 2:
                val = parts[1]
                if " " in val:
                    val = val.split(" ")[0]
                return val
    return None


def wait_for_status(
    client: cmux, tab_id: str, expected: str | None, timeout: float = 4.0
) -> str | None:
    start = time.time()
    while time.time() - start < timeout:
        status = get_status(client, tab_id)
        if expected is None and status is None:
            return None
        if status == expected:
            return status
        time.sleep(0.1)
    return get_status(client, tab_id)


def assert_status(client: cmux, tab_id: str, expected: str, context: str) -> None:
    status = wait_for_status(client, tab_id, expected)
    if status != expected:
        raise AssertionError(f"Expected '{expected}' {context}, got '{status}'")


def fail(message: str) -> int:
    print(f"FAIL: {message}")
    return 1


def main() -> int:
    try:
        cli_path = resolve_cmux_cli()
    except Exception as exc:
        return fail(str(exc))

    try:
        with cmux() as client:
            client.set_app_focus(False)

            workspace_id = client.current_workspace()
            surfaces = client.list_surfaces()
            if not surfaces:
                return fail("Expected at least one surface")

            focused = next((s for s in surfaces if s[2]), surfaces[0])
            surface_id = focused[1]

            hook_env = os.environ.copy()
            hook_env["CMUX_SOCKET_PATH"] = client.socket_path
            hook_env["CMUX_WORKSPACE_ID"] = workspace_id
            hook_env["CMUX_SURFACE_ID"] = surface_id

            session_id = f"sess-{uuid.uuid4().hex}"

            def hook(subcommand: str, payload: dict) -> str:
                return run_claude_hook(cli_path, client.socket_path, subcommand, payload, hook_env)

            def reset_to_running() -> None:
                hook("prompt-submit", {"session_id": session_id})
                assert_status(client, workspace_id, "Running", "after prompt-submit reset")

            # 1) session-start -> "Running"
            hook("session-start", {"session_id": session_id})
            assert_status(client, workspace_id, "Running", "after session-start")
            print("  [ok] session-start sets Running")

            # 2) permission_prompt (snake_case) -> "Needs input"
            hook("notification", {
                "session_id": session_id,
                "notification_type": "permission_prompt",
                "message": "Claude needs permission to use Bash",
            })
            assert_status(client, workspace_id, "Needs", "after permission_prompt")
            print("  [ok] permission_prompt sets Needs input")

            # 3) prompt-submit -> "Running"
            reset_to_running()
            print("  [ok] prompt-submit resets to Running")

            # 4) auth_success -> preserves "Running"
            hook("notification", {
                "session_id": session_id,
                "notification_type": "auth_success",
                "message": "Authentication successful",
            })
            time.sleep(0.5)
            status = get_status(client, workspace_id)
            if status != "Running":
                return fail(f"Expected 'Running' preserved after auth_success, got '{status}'")
            print("  [ok] auth_success preserves Running status")

            # 5) idle_prompt (snake_case) -> "Needs input"
            hook("notification", {
                "session_id": session_id,
                "notification_type": "idle_prompt",
                "message": "Claude is waiting for your input",
            })
            assert_status(client, workspace_id, "Needs", "after idle_prompt")
            print("  [ok] idle_prompt sets Needs input")

            # 6) elicitation_dialog (camelCase key) -> "Needs input"
            reset_to_running()
            hook("notification", {
                "session_id": session_id,
                "notificationType": "elicitation_dialog",
                "message": "Claude wants to ask you a question",
            })
            assert_status(client, workspace_id, "Needs", "after elicitation_dialog (camelCase key)")
            print("  [ok] elicitation_dialog via notificationType sets Needs input")

            # 7) auth_success (camelCase key) -> preserves "Running"
            reset_to_running()
            hook("notification", {
                "session_id": session_id,
                "notificationType": "auth_success",
                "message": "Authentication successful",
            })
            time.sleep(0.5)
            status = get_status(client, workspace_id)
            if status != "Running":
                return fail(f"Expected 'Running' preserved after auth_success (camelCase key), got '{status}'")
            print("  [ok] auth_success via notificationType preserves Running status")

            # 8) No notification_type -> "Needs input" (backward compat)
            hook("notification", {
                "session_id": session_id,
                "message": "Some notification without type",
            })
            assert_status(client, workspace_id, "Needs", "for untyped notification (backward compat)")
            print("  [ok] untyped notification sets Needs input (backward compat)")

            # Cleanup
            hook("stop", {"session_id": session_id})

        print("PASS: Claude hook notification_type filtering")
        return 0

    except (cmuxError, RuntimeError, AssertionError) as exc:
        return fail(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
