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


# ------------------------------------------------ update notifications (2.11+)
# A small scheduled task runs "SPX.exe --check-update" once a day (and soon after the PC starts if that time was
# missed). If spxclean.com has a newer signed SPX it shows a Windows notification once per version, or - when the
# user turned on "Install updates automatically" - downloads and installs it quietly (never while SPX is open).
def set_update_task(on):
    """Turn the daily update check on or off. Returns (ok, message)."""
    if not on:
        r = subprocess.run(["schtasks", "/delete", "/f", "/tn", S.UPDATE_TASK], capture_output=True, text=True,
                           creationflags=NO_WINDOW)
        return r.returncode == 0, (r.stderr or r.stdout).strip()
    cmd = S.self_command("--check-update") if not S.FROZEN else [S.launcher_exe(), "--check-update"]
    esc = lambda t: t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Checks spxclean.com once a day for a new version of SPX.</Description></RegistrationInfo>
  <Triggers><CalendarTrigger><StartBoundary>2026-01-01T12:00:00</StartBoundary><Enabled>true</Enabled>
    <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger></Triggers>
  <Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable><RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <ExecutionTimeLimit>PT30M</ExecutionTimeLimit><Enabled>true</Enabled></Settings>
  <Actions><Exec><Command>{esc(cmd[0])}</Command><Arguments>{esc(subprocess.list2cmdline(cmd[1:]))}</Arguments></Exec></Actions>
</Task>"""
    path = j(TEMP, f"spx-update-task-{os.getpid()}.xml")
    try:
        with open(path, "w", encoding="utf-16") as f:
            f.write(xml)
        r = subprocess.run(["schtasks", "/create", "/f", "/tn", S.UPDATE_TASK, "/xml", path], capture_output=True,
                           text=True, creationflags=NO_WINDOW)
        return r.returncode == 0, (r.stderr or r.stdout).strip()
    except OSError as e:
        return False, str(e)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def spx_window_open():
    """True if another SPX (the window) is running - then a background update must not close it."""
    try:
        out = subprocess.run(["tasklist", "/fo", "csv", "/nh", "/fi", "IMAGENAME eq SPX.exe"], capture_output=True,
                             text=True, creationflags=NO_WINDOW).stdout
    except OSError:
        return True
    return sum(1 for line in out.splitlines() if line.lower().startswith('"spx.exe"')) > 1


def background_update_check(force=False):
    """What the daily task runs (SPX.exe --check-update). Quiet: never opens a window, never raises."""
    if S.STORE or not UPDATE_URL:
        return
    cfg = S.get_settings()
    notify_on, auto = cfg.get("update_notify", True), bool(cfg.get("auto_update"))
    if not (notify_on or auto):
        return
    if not force and time.time() - float(cfg.get("update_checked") or 0) < 20 * 3600:
        return                              # at most once a day, also when the PC is started several times
    try:
        info = check_for_update()
    except (OSError, ValueError):
        return                              # offline or the site is down: try again at the next run
    S.set_setting("update_checked", time.time())
    if not info:
        return
    if auto and not spx_window_open():
        try:
            path = download_update(info)
            if not spx_window_open():       # SPX may have been opened while the update was downloading
                # first note it down and notify: the setup closes every SPX.exe, this process too
                S.set_setting("update_notified", info["version"])
                S.notify(_("SPX updated"), _("SPX was updated to version {version}.").format(version=info["version"]))
                # the setup (2.11+) installs without any window and does not open SPX afterwards
                subprocess.Popen([path, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], creationflags=NO_WINDOW)
                return
        except (OSError, ValueError):
            pass                            # couldn't download now: tell the user instead
    if notify_on and cfg.get("update_notified") != info["version"]:
        S.set_setting("update_notified", info["version"])
        S.notify(_("SPX update available"),
                 _("SPX {version} is ready. Open SPX to update - it takes a few seconds.").format(
                     version=info["version"]))
