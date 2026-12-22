"""Quick clean and the weekly auto-clean (power, idle and low-space rules, notifications).

Part of SPX, moved out of spx.py. See spxlib/__init__.py for how names are shared."""
import ctypes
import os
import shutil
import subprocess
import time
from ctypes import wintypes

import spx as S
from spx import _, AUTO_STAMP, DAY, human, N_, NO_WINDOW, running_processes, SYSDRIVE


def quick_clean(admin):
    """One click: the same safe junk as the weekly auto-clean (never the Recycle Bin), then free up RAM.
    Returns (bytes freed, files deleted, free_ram result, [(category name, reason, bytes) left alone])."""
    procs, total, files, skipped = running_processes(), 0, 0, []
    with S.open_log("quick") as log:
        for c in S.make_categories():
            if not c.auto:
                continue
            S.scan_category(c, admin, procs)
            if c.skipped_reason:
                log.write(f"# skipped {c.name}: {c.skipped_reason}\n")
                if c.size:
                    skipped.append((c.name, c.skipped_reason, c.size))
                continue
            freed, deleted, _x = S.clean_category(c, log)
            total, files = total + freed, files + deleted
        log.write(f"# total freed: {total}\n")
    return total, files, S.free_ram(admin), skipped


class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte), ("BatteryLifePercent", ctypes.c_byte),
                ("SystemStatusFlag", ctypes.c_byte), ("BatteryLifeTime", wintypes.DWORD),
                ("BatteryFullLifeTime", wintypes.DWORD)]


def on_battery():
    s = SYSTEM_POWER_STATUS()
    return bool(ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s))) and s.ACLineStatus == 0


def idle_seconds():
    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
    li = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
        return 0
    return ((ctypes.windll.kernel32.GetTickCount() - li.dwTime) & 0xFFFFFFFF) / 1000


AUTO_DEFAULTS = {"auto_ac_only": True, "auto_idle_only": False, "auto_notify": False,
                 "auto_low_space": False, "auto_low_gb": 10}


def auto_settings():
    s = S.get_settings()
    return {k: s.get(k, v) for k, v in AUTO_DEFAULTS.items()}


def log_auto_run(result, freed=0, files=0):
    with S._file_lock:
        s = S.load_json(S.SETTINGS_FILE)
        s["auto_history"] = ([{"time": time.time(), "result": result, "freed": freed, "files": files}]
                             + s.get("auto_history", []))[:10]
        S.save_json(S.SETTINGS_FILE, s)


def notify(title, text):
    """A small Windows notification (balloon) that disappears by itself."""
    ps = ("Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; "
          "$n=New-Object System.Windows.Forms.NotifyIcon; $n.Icon=[System.Drawing.SystemIcons]::Information; "
          "$n.Visible=$true; $n.ShowBalloonTip(8000,$env:SPX_T,$env:SPX_M,'Info'); Start-Sleep 9; $n.Dispose()")
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
                         creationflags=NO_WINDOW, env={**os.environ, "SPX_T": title, "SPX_M": text})
    except OSError:
        pass


def run_auto_clean(force=False):
    # the daily task also notes the drive for Space history (once a day, before anything is cleaned)
    try:
        if S.snapshot_due():
            S.take_snapshot()
    except Exception:
        pass
    try:
        last = float(open(AUTO_STAMP).read().strip())
    except (OSError, ValueError):
        last = 0
    cfg = auto_settings()
    due = time.time() - last >= 7 * DAY
    low = False
    if cfg["auto_low_space"] and not due:
        try:
            low = shutil.disk_usage(SYSDRIVE).free < float(cfg["auto_low_gb"]) * 2 ** 30 and time.time() - last >= DAY
        except (OSError, ValueError):
            low = False
    if not force and not due and not low:
        return
    if not force and cfg["auto_ac_only"] and on_battery():
        log_auto_run(N_("Skipped - the PC was on battery (tries again tomorrow)"))
        return
    if not force and cfg["auto_idle_only"] and idle_seconds() < 10 * 60:
        log_auto_run(N_("Skipped - you were using the PC (tries again tomorrow)"))
        return
    if not S.load_exclusions():        # can't tell which folders the user excluded: clean nothing, try tomorrow
        return
    admin, procs = S.is_admin(), running_processes()
    with S.open_log("auto") as log:
        total = files = 0
        for c in S.make_categories():
            if not c.auto:
                continue
            S.scan_category(c, admin, procs)
            if c.skipped_reason:
                log.write(f"# skipped {c.name}: {c.skipped_reason}\n")
                continue
            freed, deleted, _x = S.clean_category(c, log)
            total, files = total + freed, files + deleted
        log.write(f"# total freed: {total}\n")
    os.makedirs(S.INSTALL_DIR, exist_ok=True)
    with open(AUTO_STAMP, "w") as f:
        f.write(str(time.time()))
    S.add_stats(auto_cleans=1, bytes_freed=total, files_deleted=files, biggest_clean=total)
    log_auto_run("Low space on " + SYSDRIVE[:2] if low and not due else N_("Weekly clean"), total, files)
    if cfg["auto_notify"]:
        notify(_("SPX auto-clean"), _("Freed {total} of junk ({files:,} files).").format(total=human(total), files=files))
    S.report("auto_clean", total, wait=True)
