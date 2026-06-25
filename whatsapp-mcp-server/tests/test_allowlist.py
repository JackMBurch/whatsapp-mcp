"""Self-contained tests for the conversation-allowlist enforcement in whatsapp.py.

No WhatsApp bridge, network, or real database required: a throwaway SQLite DB with
fake chats is built in a temp dir and whatsapp.MESSAGES_DB_PATH is pointed at it.

Run with the server's venv (so `requests`/`mcp` import):

    whatsapp-mcp-server/.venv/bin/python -m pytest whatsapp-mcp-server/tests/
    # or, without pytest:
    whatsapp-mcp-server/.venv/bin/python whatsapp-mcp-server/tests/test_allowlist.py
"""
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_PATH = os.path.join(HERE, "..", "whatsapp.py")

ALLOWED_DIRECT = "1111111111@s.whatsapp.net"
OFFLIST_DIRECT = "9999999999@s.whatsapp.net"
ALLOWED_GROUP = "120363000000000000@g.us"

# --- one-time fixture: temp DB + temp allowlist file, patched module ---------
_TMP = tempfile.mkdtemp(prefix="wa-allowlist-test-")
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
    ])
    c.executemany("INSERT INTO messages VALUES (?,?,?,?,?,?,?)", [
        ("m1", ALLOWED_DIRECT, "1111111111", "hi from alice", "2026-06-20 10:00:00", 0, None),
        ("m2", OFFLIST_DIRECT, "9999999999", "secret from mallory", "2026-06-21 10:00:00", 0, None),
        ("m3", ALLOWED_GROUP, "1111111111", "group hello", "2026-06-22 10:00:00", 0, None),
    ])
    conn.commit()
    conn.close()


def _load_module():
    sys.modules.setdefault("audio", types.ModuleType("audio"))  # stub optional dep
    os.environ["WHATSAPP_ALLOWED_CONFIG"] = _CFG  # read at import time
    spec = importlib.util.spec_from_file_location("whatsapp_under_test", SERVER_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.MESSAGES_DB_PATH = _DB
    return mod


_build_db()
wa = _load_module()


def set_allowlist(jids):
    """Rewrite the allowlist file (whatsapp.py re-reads it on every call)."""
    json.dump({"allowed": [{"jid": j} for j in jids]}, open(_CFG, "w"))


# --- reads restricted to allowlisted conversations --------------------------
def test_list_chats_filters_to_allowlist():
    set_allowlist([ALLOWED_DIRECT, ALLOWED_GROUP])
    jids = {ch.jid for ch in wa.list_chats(limit=50)}
    assert ALLOWED_DIRECT in jids
    assert ALLOWED_GROUP in jids       # groups supported
    assert OFFLIST_DIRECT not in jids


def test_list_messages_hides_offlist_content():
    set_allowlist([ALLOWED_DIRECT, ALLOWED_GROUP])
    out = wa.list_messages(limit=50, include_context=False)
    assert "hi from alice" in out
    assert "group hello" in out
    assert "secret from mallory" not in out


def test_get_chat_guarded():
    set_allowlist([ALLOWED_DIRECT, ALLOWED_GROUP])
    assert wa.get_chat(ALLOWED_DIRECT) is not None
    assert wa.get_chat(ALLOWED_GROUP) is not None
    assert wa.get_chat(OFFLIST_DIRECT) is None


def test_search_contacts_filters():
    set_allowlist([ALLOWED_DIRECT, ALLOWED_GROUP])
    jids = {ct.jid for ct in wa.search_contacts("a")}
    assert ALLOWED_DIRECT in jids
    assert OFFLIST_DIRECT not in jids


def test_get_contact_chats_filters():
    set_allowlist([ALLOWED_DIRECT, ALLOWED_GROUP])
    assert ALLOWED_DIRECT in {ch.jid for ch in wa.get_contact_chats(ALLOWED_DIRECT)}
    assert wa.get_contact_chats(OFFLIST_DIRECT) == []


def test_get_last_interaction_guarded():
    set_allowlist([ALLOWED_DIRECT, ALLOWED_GROUP])
    assert "hi from alice" in wa.get_last_interaction(ALLOWED_DIRECT)
    # Off-list returns the generic "no interaction" sentinel -- never real content,
    # and indistinguishable from an allowlisted-but-empty chat (no existence oracle).
    off = wa.get_last_interaction(OFFLIST_DIRECT)
    assert "secret from mallory" not in off
    assert "No previous interaction" in off


# --- bare-phone shortcut resolves direct chats only -------------------------
def test_bare_phone_matches_direct_chat():
    set_allowlist([ALLOWED_DIRECT])
    assert wa.is_allowed("1111111111") is True          # bare phone -> direct chat
    assert wa.is_allowed(ALLOWED_DIRECT) is True


def test_bare_id_never_matches_group():
    # A group is allowlisted by its full @g.us JID; passing the bare group id
    # must NOT resolve to it (the shortcut is for direct chats only).
    set_allowlist([ALLOWED_GROUP])
    assert wa.is_allowed(ALLOWED_GROUP) is True
    assert wa.is_allowed("120363000000000000") is False


# --- sends / downloads guarded ----------------------------------------------
def test_send_offlist_refused_before_http():
    set_allowlist([ALLOWED_DIRECT, ALLOWED_GROUP])
    ok, msg = wa.send_message(OFFLIST_DIRECT, "hello")
    assert ok is False and "not in allowed" in msg


def test_send_allowed_passes_guard():
    # No bridge running, so this fails at the HTTP layer -- but NOT at the allowlist,
    # which is what we're asserting (the guard let it through).
    set_allowlist([ALLOWED_GROUP])
    _, msg = wa.send_message(ALLOWED_GROUP, "hi")
    assert "not in allowed" not in msg


def test_download_media_guarded():
    set_allowlist([ALLOWED_DIRECT])
    assert wa.download_media("m2", OFFLIST_DIRECT) is None


# --- fail closed ------------------------------------------------------------
def test_empty_allowlist_blocks_everything():
    set_allowlist([])
    assert wa.list_chats(limit=50) == []
    assert wa.get_chat(ALLOWED_DIRECT) is None
    ok, msg = wa.send_message(ALLOWED_DIRECT, "hi")
    assert ok is False and "not in allowed" in msg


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
