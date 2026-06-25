# Using this fork with Claude Code

This fork enforces a **conversation allowlist** inside the server (see the main README), but a
complete safety setup has **two layers**, and only the first lives in this repo:

1. **Server-side (this repo):** reads and sends are restricted to the JIDs in
   `WHATSAPP_ALLOWED_CONFIG`. Fails closed. Nothing the MCP client does can widen this.
2. **Client-side (your Claude Code config):** require a **confirmation prompt** before any
   non-readonly tool runs, while letting read-only tools run silently.

This doc shows abstracted examples of layer 2. Replace every `/path/to/...` with absolute paths and
keep your real allowlist file out of version control.

## 1. Register the MCP server (`.mcp.json`)

The server key (`whatsapp`) becomes the tool prefix — tools are exposed as `mcp__whatsapp__*`.

```json
{
  "mcpServers": {
    "whatsapp": {
      "command": "/path/to/whatsapp-mcp/whatsapp-mcp-server/.venv/bin/python",
      "args": ["/path/to/whatsapp-mcp/whatsapp-mcp-server/main.py"],
      "env": {
        "WHATSAPP_ALLOWED_CONFIG": "/path/to/whatsapp-allowed.json"
      }
    }
  }
}
```

The `command` above uses a local venv (`python -m venv .venv && .venv/bin/pip install -e .` or install
the deps in `pyproject.toml`). If you use [uv](https://docs.astral.sh/uv/) instead, replace it with:

```json
"command": "uv",
"args": ["--directory", "/path/to/whatsapp-mcp/whatsapp-mcp-server", "run", "main.py"]
```

## 2. Gate writes with permission rules (`settings.json`)

Put the read-only tools in `allow` so they run without prompting, and the write/side-effecting tools
in `ask` so each one requires confirmation. See `claude-code-settings.example.json` in this repo for a
copy-pasteable version:

```json
{
  "permissions": {
    "allow": [
      "mcp__whatsapp__search_contacts",
      "mcp__whatsapp__list_messages",
      "mcp__whatsapp__list_chats",
      "mcp__whatsapp__get_chat",
      "mcp__whatsapp__get_direct_chat_by_contact",
      "mcp__whatsapp__get_contact_chats",
      "mcp__whatsapp__get_last_interaction",
      "mcp__whatsapp__get_message_context"
    ],
    "ask": [
      "mcp__whatsapp__send_message",
      "mcp__whatsapp__send_file",
      "mcp__whatsapp__send_audio_message",
      "mcp__whatsapp__download_media"
    ]
  }
}
```

### Why `ask` (and not just a careful mode)

Per the [Claude Code permission-modes docs](https://code.claude.com/docs/en/permission-modes),
explicit `ask` rules **force a prompt in every mode** — including `auto` and `bypassPermissions`. So
these rules guarantee a human confirmation on every send even when the session is otherwise running
unattended. This is independent of the server-side allowlist: the allowlist decides *whether a chat
is reachable at all*; the `ask` rule decides *whether you get asked before a reachable send happens*.

Scope these rules to wherever you registered the server — user-level settings
(`~/.claude/settings.json`) if WhatsApp should be available everywhere, or a project's
`.claude/settings.json` to keep it to one repo.

## 3. Verify your setup

Run the checker against your project to confirm the wiring is correct before you trust it:

```bash
python scripts/check_claude_setup.py /path/to/your/project
```

It reports an error if any write tool (`send_*`, `download_media`) is missing from `ask` or has
leaked into `allow`, if a wildcard/whole-server `allow` would auto-approve writes, or if the
allowlist file is missing/invalid. An empty allowlist is a warning (fail-closed: nothing reachable
until you add JIDs). Exit code is non-zero on any error, so it can run in CI. The checker finds the
server by its `WHATSAPP_ALLOWED_CONFIG` env var, so it works whatever you named the server.

## Running the test suite

The server-side enforcement and the checker both have self-contained tests (no bridge, network, or
real data needed). Use the server venv so `requests`/`mcp` import:

```bash
# with pytest (install the dev extra once: pip install -e ".[dev]")
whatsapp-mcp-server/.venv/bin/python -m pytest whatsapp-mcp-server/tests/

# or plain python (no pytest required)
whatsapp-mcp-server/.venv/bin/python whatsapp-mcp-server/tests/test_allowlist.py
whatsapp-mcp-server/.venv/bin/python whatsapp-mcp-server/tests/test_config_checker.py
```
