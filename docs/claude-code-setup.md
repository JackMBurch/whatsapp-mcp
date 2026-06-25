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

## Protect the database from direct access

> [!WARNING]
> The MCP allowlist and the `ask` rules above govern only the **MCP tools**. They do nothing to stop
> a shell command or file read from reaching the raw data. All messages live in a plaintext SQLite
> file at `whatsapp-bridge/store/messages.db` (alongside `whatsapp.db`, which holds your login
> session), and the bridge serves an unauthenticated HTTP API on `localhost:8080`. Without the extra
> controls below, an agent in `auto`/`bypassPermissions` mode could run, with no prompt:
>
> ```bash
> sqlite3 whatsapp-bridge/store/messages.db "SELECT * FROM messages"   # every chat
> strings whatsapp-bridge/store/messages.db                            # same, no sqlite needed
> curl -s localhost:8080/api/download -d '{"message_id":"...","chat_jid":"..."}'  # off-list media
> ```
>
> and read conversations the allowlist was meant to hide.

To make the database reachable **only** through the guarded MCP tools, add two layers. Use absolute
paths to the store directory (adjust to where you cloned this repo):

```json
{
  "permissions": {
    "deny": [
      "Read(//ABS/PATH/whatsapp-mcp/whatsapp-bridge/store/**)",
      "Edit(//ABS/PATH/whatsapp-mcp/whatsapp-bridge/store/**)"
    ]
  },
  "sandbox": {
    "enabled": true,
    "allowUnsandboxedCommands": false,
    "filesystem": {
      "denyRead": ["/ABS/PATH/whatsapp-mcp/whatsapp-bridge/store"]
    }
  }
}
```

- **`permissions.deny`** blocks Claude's built-in `Read`/`Edit`/`Grep`/`Glob` tools and the file
  commands it recognizes in Bash (`cat`, `head`, `tail`, `sed`). Deny rules are evaluated before
  any allow rule and **apply in every permission mode, including `auto`**. The `//` prefix means an
  absolute filesystem path.
- **`sandbox.filesystem.denyRead`** is the part that actually closes the hole. Deny rules do **not**
  cover arbitrary subprocesses — `sqlite3`, `python`, `strings`, `xxd`, `curl` would still read the
  file. The sandbox enforces the boundary at the OS level (bubblewrap on Linux, Seatbelt on macOS)
  for **every** Bash subprocess and its children, so none of those can read the directory, and the
  bridge's `localhost:8080` API is unreachable from sandboxed Bash too.
- **`allowUnsandboxedCommands: false`** (the "Strict sandbox mode" shown on the `/sandbox` Overrides
  tab) is required for a *hard* guarantee. By default this is `true`: when a command fails because of
  a sandbox restriction, Claude may retry it with `dangerouslyDisableSandbox`, which runs it
  **outside** the sandbox. A `denyRead`-blocked `sqlite3 .../messages.db` could therefore be retried
  unsandboxed and slip through, because the `deny` rules above do not cover `sqlite3`. Setting this
  to `false` makes `dangerouslyDisableSandbox` ignored entirely, so a sandbox-denied read can never
  fall back. The cost: commands that genuinely cannot be sandboxed (e.g. `docker`, tools needing a
  not-yet-allowed network host) hard-fail instead of falling back; add those to
  `sandbox.excludedCommands` as needed.

### What this does and does not touch

The sandbox is a per-command wrapper around the **Bash tool that Claude Code runs**, not a
system-wide rule. It does not change file permissions on disk and does not affect:

- you running `sqlite3 .../messages.db` in your own terminal,
- the Go bridge you run in your terminal,
- the **MCP server itself** — Claude Code launches it as its own process (not via the Bash tool), so
  it is outside the sandbox and keeps reading the DB and enforcing the allowlist normally.

That is exactly why these controls block *direct* access without breaking the *MCP* path.

### Requirements and setup (Linux/macOS)

- **macOS:** nothing to install (built-in Seatbelt).
- **Linux/WSL2:** install `bubblewrap` and `socat` (e.g. `sudo apt-get install bubblewrap socat`, or
  `sudo pacman -S bubblewrap socat` on Arch). The optional seccomp helper is
  `npm install -g @anthropic-ai/sandbox-runtime`.
- Put the config in **user settings** (`~/.claude/settings.json`) rather than project settings, so the
  database is protected from a Claude Code session started in *any* directory, not just this project.
- Restart Claude Code, then run `/sandbox` to confirm it is active and dependencies are satisfied.

Verify the boundary holds. From a **Claude Code Bash call** these should be blocked, while the same
commands in your **own terminal** still return data:

```bash
sqlite3 .../whatsapp-bridge/store/messages.db "SELECT count(*) FROM messages"
cat .../whatsapp-bridge/store/messages.db | head -c 16
```

> [!IMPORTANT]
> **A blocked read reports the file as *missing*, not *forbidden*** — the sandbox masks the path as
> `ENOENT`. So `sqlite3 … "SELECT …"` → `no such table: messages` (it opens an empty DB at the masked
> path) and `cat`/`strings` → `No such file or directory`. **These mean the block is working, not that
> data is lost.** The DB is intact — verify with the same command in your own terminal. If a Claude
> Code Bash call returns real data, the sandbox isn't enforcing: recheck `/sandbox` (Strict mode on)
> and that `sandbox.enabled` is in *user* settings, then restart.

See [Claude Code sandboxing](https://code.claude.com/docs/en/sandboxing) and
[permissions](https://code.claude.com/docs/en/permissions) for the full reference.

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
