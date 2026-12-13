"""Removing the old Windows (Windows.old) and restarting SPX as administrator (Deep clean mode).

Part of SPX, moved out of spx.py. See spxlib/__init__.py for how names are shared."""
import ctypes
import datetime
import glob
import os
import subprocess
import time
import winreg
from ctypes import wintypes

import spx as S
from spx import j, NO_WINDOW, running_processes, self_command, SYSDRIVE, walk_files


# ------------------------------------------------------------- old Windows
OLD_WIN = j(SYSDRIVE, "Windows.old")
PERSONAL_DIRS = ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music", "OneDrive",
                 "Saved Games", "Favorites")
VOLUME_CACHES = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\VolumeCaches"
# Disk Cleanup handlers that belong to a finished Windows upgrade
OLD_WIN_HANDLERS = ("Previous Installations", "Temporary Setup Files", "Windows Upgrade Log Files")
SAGE_ID = 42   # our private Disk Cleanup preset number (cleanmgr /sagerun:42)


def old_windows_info():
    """Facts about Windows.old: when it was made and whether personal files are inside it."""
    if not os.path.isdir(OLD_WIN):
        return None
    made = datetime.datetime.fromtimestamp(os.stat(OLD_WIN).st_ctime)
    personal = []
    users = j(OLD_WIN, "Users")
    try:
        names = os.listdir(users)
    except OSError:
        names = []
    for user in names:
        if user.lower() in ("default", "default user", "all users"):
            continue
        for sub in PERSONAL_DIRS:
            folder = j(users, user, sub)
            if os.path.isdir(folder):
                count = size = 0
                for _x, s, _x in walk_files(folder):
                    count += 1
                    size += s
                if count:
                    personal.append((folder, count, size))
    return {"created": made, "auto": made + datetime.timedelta(days=10), "personal": personal}


OLD_WIN_LOG_PREFIX = "old_windows_"


def remove_old_windows():
    """Runs as administrator. Windows.old belongs to the system, so SPX uses Windows' own tools:
      1. DISM /Remove-OSUninstall - the official command that removes the 'go back' backup
      2. Disk Cleanup's 'Previous Windows installation(s)' run silently (fallback)
    Every step is written to a log. Exit code: 0 removed, 1 still there, 3 no admin rights."""
    os.makedirs(S.LOG_DIR, exist_ok=True)
    log_path = j(S.LOG_DIR, datetime.datetime.now().strftime(f"{OLD_WIN_LOG_PREFIX}%Y-%m-%d_%H-%M-%S.log"))
    with open(log_path, "w", encoding="utf-8") as log:
        def say(msg):
            log.write(f"[{time.strftime('%H:%M:%S')}] {msg}\n")
            log.flush()

        def run(cmd):
            say("run: " + subprocess.list2cmdline(cmd))
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", creationflags=NO_WINDOW)
                out = (r.stdout + r.stderr).strip()
                say(f"exit code {r.returncode}: " + " | ".join(l.strip() for l in out.splitlines()[-6:] if l.strip()))
            except OSError as e:
                say(f"could not start: {e}")

        say(f"SPX {S.APP_VERSION}, admin rights: {S.is_admin()}, Windows.old present: {os.path.isdir(OLD_WIN)}")
        if not S.is_admin():
            say("stopped: administrator rights are needed")
            return 3

        # 1. official rollback removal
        run(["dism.exe", "/Online", "/Remove-OSUninstall", "/NoRestart"])
        say(f"after DISM, Windows.old present: {os.path.isdir(OLD_WIN)}")

        # 2. Disk Cleanup preset, silent
        if os.path.isdir(OLD_WIN):
            flag = f"StateFlags{SAGE_ID:04d}"
            access = winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY
            for name in OLD_WIN_HANDLERS:
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, f"{VOLUME_CACHES}\\{name}", 0, access) as k:
                        winreg.SetValueEx(k, flag, 0, winreg.REG_DWORD, 2)
                    say(f"Disk Cleanup item selected: {name}")
                except OSError as e:
                    say(f"could not select Disk Cleanup item {name}: {e}")
            try:
                run(["cleanmgr.exe", f"/sagerun:{SAGE_ID}"])
                # cleanmgr can hand the work to another cleanmgr process - wait for it to finish
                for _x in range(1800):
                    if "cleanmgr.exe" not in running_processes():
                        break
                    time.sleep(1)
            finally:
                for name in OLD_WIN_HANDLERS:   # leave Disk Cleanup's settings as we found them
                    try:
                        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, f"{VOLUME_CACHES}\\{name}", 0, access) as k:
                            winreg.DeleteValue(k, flag)
                    except OSError:
                        pass
            say(f"after Disk Cleanup, Windows.old present: {os.path.isdir(OLD_WIN)}")

        gone = not os.path.isdir(OLD_WIN)
        say("RESULT: removed" if gone else "RESULT: still present")
        return 0 if gone else 1


def latest_old_windows_log():
    logs = sorted(glob.glob(j(S.LOG_DIR, OLD_WIN_LOG_PREFIX + "*.log")))
    return logs[-1] if logs else None


class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


def run_self_as_admin(*args):
    """Start SPX with admin rights (Windows asks the user) and wait. Returns exit code, or None if refused."""
    if S.is_admin():
        if "--remove-old-windows" in args:
            return remove_old_windows()
    cmd = self_command(*args)
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x40                       # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb, info.lpFile = "runas", cmd[0]
    info.lpParameters = subprocess.list2cmdline(cmd[1:])
    info.nShow = 0
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)) or not info.hProcess:
        return None
    k32 = ctypes.windll.kernel32
    k32.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)
    code = wintypes.DWORD()
    k32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    k32.CloseHandle(info.hProcess)
    return code.value
