"""Unit tests for scripts/check_claude_setup.py.

Builds throwaway project directories (.mcp.json + .claude/settings.json +
allowlist file) and asserts the checker accepts a correct setup and rejects the
common mistakes a new user can make. No real project or paths involved, so this
passes anywhere the fork is cloned.

    whatsapp-mcp-server/.venv/bin/python -m pytest whatsapp-mcp-server/tests/
    # or plain:
    python whatsapp-mcp-server/tests/test_config_checker.py
"""
import importlib.util
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CHECKER_PATH = os.path.join(HERE, "..", "..", "scripts", "check_claude_setup.py")

spec = importlib.util.spec_from_file_location("check_claude_setup", CHECKER_PATH)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)

READ = checker.READ_TOOLS
WRITE = checker.WRITE_TOOLS


def make_project(tmp, *, key="whatsapp", allow=None, ask=None, allowed_jids=("x@s.whatsapp.net",),
                 write_allowlist=True):
    """Write a project tree and return its path. Defaults produce a *correct* setup."""
    proj = tempfile.mkdtemp(dir=tmp)
    allow_path = os.path.join(proj, "whatsapp-allowed.json")
    # .mcp.json
    json.dump({"mcpServers": {key: {
        "command": "/path/to/.venv/bin/python",
        "args": ["/path/to/main.py"],
        "env": {"WHATSAPP_ALLOWED_CONFIG": allow_path},
    }}}, open(os.path.join(proj, ".mcp.json"), "w"))
    # .claude/settings.json
    os.makedirs(os.path.join(proj, ".claude"))
    if allow is None:
        allow = [f"mcp__{key}__{t}" for t in READ]
    if ask is None:
        ask = [f"mcp__{key}__{t}" for t in WRITE]
    json.dump({"permissions": {"allow": allow, "ask": ask}},
              open(os.path.join(proj, ".claude", "settings.json"), "w"))
    # allowlist file
    if write_allowlist:
        json.dump({"allowed": [{"jid": j} for j in allowed_jids]}, open(allow_path, "w"))
    return proj


def run(proj):
    """Run the checker against project `proj` with only its own settings file."""
    settings = [os.path.join(proj, ".claude", "settings.json")]
    return checker.check_project(proj, settings_files=settings)


def test_correct_setup_passes():
    with tempfile.TemporaryDirectory() as tmp:
        errors, warnings, _ = run(make_project(tmp))
        assert errors == [], errors
        assert warnings == []


def test_works_under_any_server_key():
    with tempfile.TemporaryDirectory() as tmp:
        errors, _, info = run(make_project(tmp, key="wa_personal"))
        assert errors == []
        assert any("wa_personal" in line for line in info)


def test_missing_write_in_ask_fails():
    with tempfile.TemporaryDirectory() as tmp:
        ask = [f"mcp__whatsapp__{t}" for t in WRITE if t != "send_message"]
        errors, _, _ = run(make_project(tmp, ask=ask))
        assert any("send_message" in e and "ask" in e for e in errors)


def test_write_in_allow_fails():
    with tempfile.TemporaryDirectory() as tmp:
        allow = [f"mcp__whatsapp__{t}" for t in READ] + ["mcp__whatsapp__send_message"]
        errors, _, _ = run(make_project(tmp, allow=allow))
        assert any("send_message" in e and "allow" in e for e in errors)


def test_wildcard_allow_fails():
    with tempfile.TemporaryDirectory() as tmp:
        allow = ["mcp__whatsapp__*"]
        errors, _, _ = run(make_project(tmp, allow=allow))
        assert any("auto-approve" in e for e in errors)


def test_partial_glob_allow_on_writes_fails():
    # A partial wildcard like 'send*' auto-approves every send_* tool and must
    # be rejected even though it is not a whole-server wildcard.
    with tempfile.TemporaryDirectory() as tmp:
        allow = [f"mcp__whatsapp__{t}" for t in READ] + ["mcp__whatsapp__send*"]
        errors, _, _ = run(make_project(tmp, allow=allow))
        assert any("send_message" in e and "send*" in e for e in errors)
        assert any("send_file" in e for e in errors)


def test_glob_covered_reads_do_not_warn():
    # A read-covering glob means those reads won't prompt, so no read-only warning.
    with tempfile.TemporaryDirectory() as tmp:
        allow = ["mcp__whatsapp__get*", "mcp__whatsapp__list_messages",
                 "mcp__whatsapp__list_chats", "mcp__whatsapp__search_contacts"]
        errors, warnings, _ = run(make_project(tmp, allow=allow))
        assert errors == [], errors
        assert not any("read-only" in w for w in warnings)


def test_empty_allowlist_warns_not_errors():
    with tempfile.TemporaryDirectory() as tmp:
        errors, warnings, _ = run(make_project(tmp, allowed_jids=()))
        assert errors == []
        assert any("empty" in w for w in warnings)


def test_missing_allowlist_file_errors():
    with tempfile.TemporaryDirectory() as tmp:
        errors, _, _ = run(make_project(tmp, write_allowlist=False))
        assert any("allowlist file missing" in e for e in errors)


def test_missing_reads_in_allow_warn_only():
    with tempfile.TemporaryDirectory() as tmp:
        errors, warnings, _ = run(make_project(tmp, allow=[]))
        assert errors == []  # reads not allow-listed is only a convenience warning
        assert len([w for w in warnings if "read-only" in w]) == len(READ)


def test_multiple_whatsapp_servers_errors():
    with tempfile.TemporaryDirectory() as tmp:
        proj = tempfile.mkdtemp(dir=tmp)
        env = {"WHATSAPP_ALLOWED_CONFIG": os.path.join(proj, "a.json")}
        json.dump({"mcpServers": {
            "whatsapp": {"command": "x", "env": env},
            "whatsapp2": {"command": "x", "env": env},
        }}, open(os.path.join(proj, ".mcp.json"), "w"))
        os.makedirs(os.path.join(proj, ".claude"))
        json.dump({"permissions": {}}, open(os.path.join(proj, ".claude", "settings.json"), "w"))
        errors, _, _ = checker.check_project(
            proj, settings_files=[os.path.join(proj, ".claude", "settings.json")])
        assert any("multiple MCP servers" in e for e in errors)


def test_no_whatsapp_server_errors():
    with tempfile.TemporaryDirectory() as tmp:
        proj = tempfile.mkdtemp(dir=tmp)
        json.dump({"mcpServers": {"other": {"command": "x"}}},
                  open(os.path.join(proj, ".mcp.json"), "w"))
        os.makedirs(os.path.join(proj, ".claude"))
        json.dump({"permissions": {}}, open(os.path.join(proj, ".claude", "settings.json"), "w"))
        errors, _, _ = checker.check_project(
            proj, settings_files=[os.path.join(proj, ".claude", "settings.json")])
        assert any("WHATSAPP_ALLOWED_CONFIG" in e for e in errors)


if __name__ == "__main__":
    failures = []
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except AssertionError as e:
                print(f"FAIL {name}: {e}")
                failures.append(name)
    print("\n" + ("ALL PASS" if not failures else f"{len(failures)} FAILED: {failures}"))
    sys.exit(1 if failures else 0)
