"""End-to-end output-schema tests for the FastMCP tool layer in main.py.

FastMCP derives an output schema from each tool's return annotation and validates
the returned value against it. The whatsapp.py helpers return dataclass instances,
so the tools must convert them to dicts or FastMCP raises
"Input should be a valid dictionary". These tests call the tools through
`mcp.call_tool(...)` (the same path the server uses) against a throwaway DB, so a
regression in that serialization is caught without a bridge, network, or real data.

    whatsapp-mcp-server/.venv/bin/python -m pytest whatsapp-mcp-server/tests/
    # or, without pytest:
    whatsapp-mcp-server/.venv/bin/python whatsapp-mcp-server/tests/test_mcp_tools.py
"""
import asyncio
import importlib
import json
import os
import sqlite3
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_DIR = os.path.join(HERE, "..")

ALLOWED_DIRECT = "1111111111@s.whatsapp.net"
OFFLIST_DIRECT = "9999999999@s.whatsapp.net"
ALLOWED_GROUP = "120363000000000000@g.us"
ALLOWED_EMPTY = "2222222222@s.whatsapp.net"  # allowlisted but has no messages

_TMP = tempfile.mkdtemp(prefix="wa-mcp-tools-test-")
_DB = os.path.join(_TMP, "messages.db")
_CFG = os.path.join(_TMP, "allow.json")


def _build_db():
    conn = sqlite3.connect(_DB)
    c = conn.cursor()
    c.execute("CREATE TABLE chats (jid TEXT PRIMARY KEY, name TEXT, last_message_time TIMESTAMP)")
    c.execute("CREATE TABLE messages (id TEXT, chat_jid TEXT, sender TEXT, content TEXT, "
              "timestamp TIMESTAMP, is_from_me INTEGER, media_type TEXT)")
    c.executemany("INSERT INTO chats VALUES (?,?,?)", [
        (ALLOWED_DIRECT, "Alice", "2026-06-20 10:00:00"),
        (OFFLIST_DIRECT, "Mallory", "2026-06-21 10:00:00"),
        (ALLOWED_GROUP, "Family", "2026-06-22 10:00:00"),
        (ALLOWED_EMPTY, "Bob", None),
    ])
    c.executemany("INSERT INTO messages VALUES (?,?,?,?,?,?,?)", [
        ("m1", ALLOWED_DIRECT, "1111111111", "hi from alice", "2026-06-20 10:00:00", 0, None),
        ("m2", OFFLIST_DIRECT, "9999999999", "secret", "2026-06-21 10:00:00", 0, None),
        ("m3", ALLOWED_GROUP, "1111111111", "group hello", "2026-06-22 10:00:00", 0, None),
    ])
    conn.commit()
    conn.close()


def _setup():
    """Import whatsapp + main against the temp DB/allowlist and return the main module."""
    json.dump({"allowed": [{"jid": ALLOWED_DIRECT}, {"jid": ALLOWED_GROUP},
                           {"jid": ALLOWED_EMPTY}]}, open(_CFG, "w"))
    os.environ["WHATSAPP_ALLOWED_CONFIG"] = _CFG
    sys.modules.setdefault("audio", types.ModuleType("audio"))  # stub optional dep
    if SERVER_DIR not in sys.path:
        sys.path.insert(0, SERVER_DIR)
    whatsapp = importlib.import_module("whatsapp")
    whatsapp.MESSAGES_DB_PATH = _DB
    main = importlib.import_module("main")
    return main


_build_db()
_main = _setup()


def _call(name, **args):
    """Invoke a tool through FastMCP (raises ToolError if output-schema validation fails)."""
    return asyncio.run(_main.mcp.call_tool(name, args))


# --- model-returning tools must serialize cleanly (the regression) ----------
def test_list_chats_returns_dicts():
    content, structured = _call("list_chats", limit=50)
    jids = {ch["jid"] for ch in structured["result"]}
    assert ALLOWED_DIRECT in jids
    assert OFFLIST_DIRECT not in jids


def test_get_chat_allowed_returns_dict():
    _, structured = _call("get_chat", chat_jid=ALLOWED_DIRECT)
    assert structured["result"]["jid"] == ALLOWED_DIRECT


def test_get_chat_offlist_returns_none():
    _, structured = _call("get_chat", chat_jid=OFFLIST_DIRECT)
    assert structured["result"] is None


def test_search_contacts_returns_dicts():
    _, structured = _call("search_contacts", query="a")
    jids = {ct["jid"] for ct in structured["result"]}
    assert ALLOWED_DIRECT in jids
    assert OFFLIST_DIRECT not in jids


def test_get_contact_chats_returns_dicts():
    _, structured = _call("get_contact_chats", jid=ALLOWED_DIRECT)
    assert ALLOWED_DIRECT in {ch["jid"] for ch in structured["result"]}


def test_get_message_context_returns_dict():
    _, structured = _call("get_message_context", message_id="m1")
    assert structured["result"]["message"]["id"] == "m1"


def test_get_last_interaction_empty_returns_string():
    # str-typed tool: an allowlisted chat with no messages must return a string,
    # not None (which would fail FastMCP's output-schema validation).
    _, structured = _call("get_last_interaction", jid=ALLOWED_EMPTY)
    assert isinstance(structured["result"], str)
    assert structured["result"]  # non-empty, human-readable


def test_get_last_interaction_with_history_returns_string():
    _, structured = _call("get_last_interaction", jid=ALLOWED_DIRECT)
    assert isinstance(structured["result"], str)
    assert "alice" in structured["result"].lower()


if __name__ == "__main__":
    failures = []
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as e:  # noqa: BLE001 - test harness reports any failure
                print(f"FAIL {name}: {type(e).__name__}: {e}")
                failures.append(name)
    print("\n" + ("ALL PASS" if not failures else f"{len(failures)} FAILED: {failures}"))
    sys.exit(1 if failures else 0)
