#!/usr/bin/env python3
"""PreToolUse hook of the spec-test-writer subagent: refuse Edit and Write outside tests/."""
import json
import os
import sys
from pathlib import Path

event = json.load(sys.stdin)
tool_input = event.get("tool_input", {})
target = Path(tool_input.get("file_path") or tool_input.get("notebook_path") or "").resolve()
tests = Path(os.environ.get("CLAUDE_PROJECT_DIR") or event.get("cwd") or ".").resolve() / "tests"
# shortcut: Bash is not checked here; /spec-implement checks `git status` after the agent returns.
if not target.is_relative_to(tests):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": f"spec-test-writer may only write under tests/, not {target}",
    }}))
