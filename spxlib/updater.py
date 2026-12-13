"""Updates from spxclean.com: check (signed version.json), download (SHA-256 checked), install.

Part of SPX, moved out of spx.py. See spxlib/__init__.py for how names are shared."""
import base64
import ctypes
import hashlib
import json
import os
import subprocess
import time
import urllib.request

import spx as S
from spxlib import ed25519
from spx import _, j, NO_WINDOW, TEMP


# ------------------------------------------------ updates (new versions are published on spxclean.com)
# version.json on the website: {"version": "2.2.0", "url": "https://spxclean.com/download/SPX.exe",
#                               "size": 12345678, "sha256": "<64 hex chars>", "notes": "What's new..."}
# The sha256 is required: SPX refuses to install a download whose fingerprint doesn't match.
# Since 2.9.1 version.json must also carry "sig": an Ed25519 signature (tools/sign_update.py) of signed_message().
# The private key never leaves the owner's PC, so a hacked website alone can't push a fake update.
UPDATE_PUBLIC_KEY = "c731904b9e125e7400d18b857f0077f9e7e263adebd9f36298b60ac223a37b2c"
if not S.FROZEN and os.environ.get("SPX_TEST_UPDATE_KEY"):      # developer testing only (tools/upd_test.py)
    UPDATE_PUBLIC_KEY = os.environ["SPX_TEST_UPDATE_KEY"]
UPDATE_URL = os.environ.get("SPX_TEST_UPDATE_URL") or "https://spxclean.com/version.json"   # env: dev testing
if S.STORE:
    UPDATE_URL = ""                     # the Microsoft Store updates Store copies
UPDATE_REPO = UPDATE_URL          # kept so the GUI knows updates are set up


def parse_version(text):
    nums = [int(n) for n in "".join(c if c.isdigit() else " " for c in str(text)).split()[:3]]
    return tuple(nums + [0] * (3 - len(nums)))


def signed_message(rel):
    """The exact bytes the owner signs: everything that decides what gets installed."""
    return "\n".join(["SPX update v1", str(rel.get("version", "")), str(rel.get("url", "")),
                      str(int(rel.get("size") or 0)), str(rel.get("sha256") or "").strip().lower()]).encode()


def signature_ok(rel):
    try:
        sig = base64.b64decode(str(rel.get("sig") or ""), validate=True)
        return ed25519.verify(bytes.fromhex(UPDATE_PUBLIC_KEY), signed_message(rel), sig)
    except ValueError:
        return False


def check_for_update():
    """Return info about a newer SPX on the website, or None. Raises OSError/ValueError if it can't check."""
    if not UPDATE_URL:
        return None
    req = urllib.request.Request(UPDATE_URL + f"?v={S.APP_VERSION}", headers={"User-Agent": "SPX-updater",
                                                                           "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=10) as r:
        rel = json.loads(r.read())
    version, url = str(rel.get("version", "")), str(rel.get("url", ""))
    secure = url.startswith("https://") or bool(os.environ.get("SPX_TEST_UPDATE_URL"))
    if not secure or parse_version(version) <= parse_version(S.APP_VERSION):
        return None
    sha = str(rel.get("sha256") or "").strip().lower()
    if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        return None                     # no valid fingerprint published - don't offer the update
    if not signature_ok(rel):
        return None                     # not signed by the owner's key: maybe not from us, never install it
    return {"version": version, "url": url, "size": int(rel.get("size") or 0), "sha256": sha,
            "notes": str(rel.get("notes") or "").strip()[:700], "page": "https://spxclean.com/"}


def download_update(info, progress=None):
    """Download the new SPX.exe to the temp folder and return its path."""
    path = j(TEMP, f"SPX-update-{info['version']}.exe")
    req = urllib.request.Request(info["url"], headers={"User-Agent": "SPX-updater"})
    got = 0
    h = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=30) as r, open(path + ".part", "wb") as f:
        total = int(r.headers.get("Content-Length") or info.get("size") or 0)
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            got += len(chunk)
            if progress:
                progress(got, total)
    with open(path + ".part", "rb") as f:
        ok = f.read(2) == b"MZ"
    if not ok or got < 1_000_000 or (total and got != total):
        os.remove(path + ".part")
        raise ValueError(_("The download was incomplete. Please try again later."))
    if h.hexdigest() != info.get("sha256"):
        os.remove(path + ".part")
        raise ValueError(_("The downloaded update didn't pass SPX's safety check, so it was not installed. "
                         "Please try again later."))
    os.replace(path + ".part", path)
    return path


def finish_update():
    """Runs from the downloaded new SPX.exe: replace the installed copy (once the old one has closed), then start it."""
    for _x in range(40):
        try:
            S.install()
            break
        except PermissionError:
            time.sleep(0.5)     # the old SPX is still closing
    else:
        ctypes.windll.user32.MessageBoxW(None, _("SPX could not be updated because it is still running. "
                                         "Close SPX and run the update again."), "SPX", 0x30)
        return
    subprocess.Popen([S.INSTALLED_EXE], creationflags=NO_WINDOW)
