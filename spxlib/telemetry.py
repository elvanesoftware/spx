"""Anonymous usage stats and error reports (only with consent) and the owner stats.

Part of SPX, moved out of spx.py. See spxlib/__init__.py for how names are shared."""
import json
import os
import platform
import sys
import threading
import urllib.request

import spx as S


# ------------------------------------------------ anonymous usage stats (only with consent)
# Supabase project of the SPX owner. The key below is the PUBLIC "anon" key: by the database rules it
# can only ADD events - it can never read them. Reading needs the owner password, checked on the server.
SUPABASE_URL = "https://tgtoktsdyjobhqyzuztr.supabase.co"
SUPABASE_KEY = "sb_publishable_HIxXbOArL6ORQch7frYpxg_AneAL3y-"   # public, insert-only (see supabase/1_setup.sql)
if not getattr(sys, "frozen", False) and os.environ.get("SPX_TEST_SERVER"):   # developer testing only
    SUPABASE_URL, SUPABASE_KEY = os.environ["SPX_TEST_SERVER"], "test-key"
EVENTS = ("install", "open", "clean", "auto_clean", "old_windows", "uninstall_program", "uninstall_spx", "error")


def stats_server_ready():
    return bool(SUPABASE_URL and SUPABASE_KEY)


def _post(path, payload, timeout=8):
    req = urllib.request.Request(
        SUPABASE_URL.rstrip("/") + path, data=json.dumps(payload).encode(), method="POST",
        headers={"apikey": SUPABASE_KEY, "Authorization": "Bearer " + SUPABASE_KEY,
                 "Content-Type": "application/json", "Prefer": "return=minimal"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
    return json.loads(body) if body else None


def report(event, amount=0, wait=False):
    """Send one anonymous event - only if the user said yes. Never sends names, files or paths."""
    if event not in EVENTS or not stats_server_ready():
        return
    s = S.get_settings()
    if s.get("telemetry") is not True:
        return
    if event == "error" and s.get("consent_version", 1) < S.CONSENT_VERSION:
        return      # said yes before error reports were in the question: never send them
    payload = {"install_id": s["install_id"], "event": event, "version": S.APP_VERSION,
               "os_build": platform.version()[:20], "bytes": int(max(amount, 0))}

    def send():
        try:
            _post("/rest/v1/events", payload)
        except Exception:
            pass        # offline or server down: just skip, never bother the user
    if wait:
        send()
    else:
        threading.Thread(target=send, daemon=True).start()


def fetch_owner_stats(password):
    """Ask the server for the global stats. The server checks the password; raises ValueError if wrong."""
    try:
        data = _post("/rest/v1/rpc/owner_stats", {"pass": password}, timeout=15)
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        if "wrong password" in detail:
            raise ValueError("Wrong password.")
        raise ValueError(f"Server error {e.code}: {detail[:200]}")
    except OSError as e:
        raise ValueError(f"Can't reach the stats server: {e}")
    # since supabase/2_update_dec_2026.sql a wrong password is an answer, not an error (so the server can count it)
    if isinstance(data, dict) and data.get("error") == "wrong password":
        raise ValueError("Wrong password.")
    if isinstance(data, dict) and data.get("error") == "locked":
        raise ValueError("Too many wrong passwords. Try again in an hour.")
    return data
