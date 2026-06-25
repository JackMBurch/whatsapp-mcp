#!/usr/bin/env python3
"""Verify a project's Claude Code setup for the WhatsApp MCP.

Run this against any repo to confirm the *client-side* safety config is correct:
the conversation allowlist is wired up, every write/side-effecting tool requires
a confirmation prompt (`ask`), and no write tool has been accidentally
auto-approved (`allow`).

    python scripts/check_claude_setup.py [PROJECT_DIR]

Exit code 0 = no errors (warnings allowed), 1 = at least one error.

This complements the server-side enforcement (see whatsapp-mcp-server/whatsapp.py
and tests/test_allowlist.py): the server decides *which conversations are
reachable*; these rules decide *whether you are asked before a reachable send*.
"""
import fnmatch
import json
import os
import sys

# Canonical tool sets, matching the @mcp.tool definitions in whatsapp-mcp-server/main.py.
READ_TOOLS = [
    "search_contacts", "list_messages", "list_chats", "get_chat",
    "get_direct_chat_by_contact", "get_contact_chats", "get_last_interaction",
    "get_message_context",
]
WRITE_TOOLS = ["send_message", "send_file", "send_audio_message", "download_media"]


def load_json(path):
    """Return parsed JSON at path, or None if missing/invalid."""
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


def find_whatsapp_servers(mcp):
    """Return [(key, server_cfg), ...] for servers registering WHATSAPP_ALLOWED_CONFIG.

    Identifying by the env var (not the key name) means the server can be
    registered under any name the user likes.
    """
    servers = (mcp or {}).get("mcpServers", {})
    return [
        (k, v) for k, v in servers.items()
        if isinstance(v, dict) and "WHATSAPP_ALLOWED_CONFIG" in (v.get("env") or {})
    ]


def gather_rules(settings_files):
    """Merge permissions.allow / permissions.ask across the given settings files."""
    allow, ask = set(), set()
    for path in settings_files:
        data = load_json(path)
        if not data:
            continue
        perms = data.get("permissions", {})
        allow.update(perms.get("allow", []))
        ask.update(perms.get("ask", []))
    return allow, ask


def check_project(project_dir, settings_files=None):
    """Check one project. Returns (errors, warnings, info) lists of strings."""
    errors, warnings, info = [], [], []
    project_dir = os.path.abspath(project_dir)

    if settings_files is None:
        settings_files = [
            os.path.join(project_dir, ".claude", "settings.json"),
            os.path.join(project_dir, ".claude", "settings.local.json"),
            os.path.expanduser("~/.claude/settings.json"),
        ]

    # 1. Locate the MCP registration.
    mcp_path = os.path.join(project_dir, ".mcp.json")
    mcp = load_json(mcp_path)
    if mcp is None:
        errors.append(f"no readable .mcp.json at {mcp_path}")
        return errors, warnings, info
    matches = find_whatsapp_servers(mcp)
    if not matches:
        errors.append("no MCP server in .mcp.json sets env.WHATSAPP_ALLOWED_CONFIG")
        return errors, warnings, info
    if len(matches) > 1:
        names = ", ".join(k for k, _ in matches)
        errors.append(f"multiple MCP servers set WHATSAPP_ALLOWED_CONFIG ({names}); expected exactly one")
        return errors, warnings, info
    key, server = matches[0]
    info.append(f"WhatsApp MCP registered as '{key}' (tools: mcp__{key}__*)")

    # 2. Validate the allowlist file.
    allow_path = server["env"]["WHATSAPP_ALLOWED_CONFIG"]
    if not os.path.isabs(allow_path):
        warnings.append(
            f"WHATSAPP_ALLOWED_CONFIG is relative ('{allow_path}'); Claude Code passes it "
            "to the server as-is, so use an absolute path in real use")
        allow_path = os.path.join(project_dir, allow_path)
    allow_data = load_json(allow_path)
    if allow_data is None:
        errors.append(f"allowlist file missing or invalid JSON: {allow_path} "
                      "(server fails closed -> nothing reachable)")
    else:
        entries = allow_data.get("allowed")
        if not isinstance(entries, list):
            errors.append(f"allowlist {allow_path} has no 'allowed' list")
        elif len(entries) == 0:
            warnings.append(f"allowlist {allow_path} is empty -> no conversations reachable "
                            "(fail-closed); add JIDs to enable access")
        else:
            info.append(f"allowlist has {len(entries)} conversation(s)")

    # 3. Validate permission rules.
    allow, ask = gather_rules(settings_files)
    prefix = f"mcp__{key}__"

    # A whole-server or wildcard allow would auto-approve every tool -> unsafe.
    whole_server = {key, prefix, f"{prefix}*", f"mcp__{key}", f"mcp__{key}*"}
    flagged = whole_server & allow
    for bad in sorted(flagged):
        errors.append(f"'{bad}' in permissions.allow auto-approves write tools; remove it")

    for tool in WRITE_TOOLS:
        name = prefix + tool
        # Match each allow rule as a glob (Claude Code permission rules support
        # `*`/`?`), so partial wildcards like 'mcp__whatsapp__send*' are caught,
        # not just an exact tool name. Skip the whole-server rules already flagged
        # above to avoid duplicate errors.
        matching = sorted(
            p for p in allow if p not in flagged and fnmatch.fnmatchcase(name, p)
        )
        if name in matching:
            errors.append(f"{name} is in permissions.allow; it must be in 'ask' (confirm before send)")
        elif matching:
            pats = ", ".join(matching)
            errors.append(f"{name} is auto-approved by allow pattern(s) [{pats}]; "
                          "write tools must be in 'ask', not 'allow'")
        if name not in ask:
            errors.append(f"{name} is not in permissions.ask; sends would not prompt for confirmation")

    for tool in READ_TOOLS:
        name = prefix + tool
        if not any(fnmatch.fnmatchcase(name, p) for p in allow):
            warnings.append(f"{name} not in permissions.allow; it will prompt every call (read-only)")

    return errors, warnings, info


def main(argv):
    project_dir = argv[1] if len(argv) > 1 else os.getcwd()
    errors, warnings, info = check_project(project_dir)

    for line in info:
        print(f"[info] {line}")
    for line in warnings:
        print(f"[WARN] {line}")
    for line in errors:
        print(f"[FAIL] {line}")

    if errors:
        print(f"\nFAIL: {len(errors)} error(s), {len(warnings)} warning(s)")
        return 1
    print(f"\nPASS: 0 errors, {len(warnings)} warning(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
