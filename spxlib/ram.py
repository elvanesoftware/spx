"""RAM cleaner: memory status, processes, freeing RAM, closing programs.

Part of SPX, moved out of spx.py. See spxlib/__init__.py for how names are shared."""
import ctypes
import os
import subprocess
import time
from ctypes import wintypes

import spx as S
from spx import _, FROZEN, NO_WINDOW


# ---------------------------------------------------------------- RAM
class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


class PERFORMANCE_INFORMATION(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("CommitTotal", ctypes.c_size_t), ("CommitLimit", ctypes.c_size_t),
                ("CommitPeak", ctypes.c_size_t), ("PhysicalTotal", ctypes.c_size_t),
                ("PhysicalAvailable", ctypes.c_size_t), ("SystemCache", ctypes.c_size_t),
                ("KernelTotal", ctypes.c_size_t), ("KernelPaged", ctypes.c_size_t),
                ("KernelNonpaged", ctypes.c_size_t), ("PageSize", ctypes.c_size_t),
                ("HandleCount", wintypes.DWORD), ("ProcessCount", wintypes.DWORD), ("ThreadCount", wintypes.DWORD)]


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _TOKEN_PRIV(ctypes.Structure):
    _fields_ = [("Count", wintypes.DWORD), ("Luid", _LUID), ("Attributes", wintypes.DWORD)]


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_psapi = ctypes.WinDLL("psapi", use_last_error=True)
_adv = ctypes.WinDLL("advapi32", use_last_error=True)
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.GetCurrentProcess.restype = wintypes.HANDLE
_k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                            ctypes.POINTER(wintypes.DWORD)]
_psapi.EnumProcesses.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
_psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
_psapi.EmptyWorkingSet.argtypes = [wintypes.HANDLE]
_adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
_adv.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.POINTER(_LUID)]
_adv.AdjustTokenPrivileges.argtypes = [wintypes.HANDLE, wintypes.BOOL, ctypes.POINTER(_TOKEN_PRIV),
                                       wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]

Q_LIMITED, VM_READ, SET_QUOTA = 0x1000, 0x10, 0x100

# Programs Windows needs. SPX lists them but never closes them.
RAM_SYSTEM = {
    "svchost.exe", "csrss.exe", "lsass.exe", "lsaiso.exe", "winlogon.exe", "wininit.exe", "services.exe",
    "smss.exe", "dwm.exe", "explorer.exe", "fontdrvhost.exe", "sihost.exe", "ctfmon.exe", "spoolsv.exe",
    "msmpeng.exe", "nissrv.exe", "mpdefendercoreservice.exe", "securityhealthservice.exe",
    "securityhealthsystray.exe", "searchhost.exe", "searchindexer.exe", "searchapp.exe",
    "startmenuexperiencehost.exe", "shellexperiencehost.exe", "shellhost.exe", "textinputhost.exe",
    "runtimebroker.exe", "audiodg.exe", "dllhost.exe", "conhost.exe", "taskhostw.exe", "wudfhost.exe",
    "smartscreen.exe", "applicationframehost.exe", "wmiprvse.exe", "lockapp.exe", "useroobebroker.exe",
    "memcompression", "registry", "system", "secure system", "dashost.exe", "sgrmbroker.exe",
    "msedgewebview2.exe", "crashpad_handler.exe", "backgroundtaskhost.exe", "systemsettingsbroker.exe",
    "wlanext.exe", "unsecapp.exe", "taskmgr.exe", "phoneexperiencehost.exe", "widgetservice.exe",
}
RAM_BROWSERS = {"chrome.exe": "Google Chrome", "msedge.exe": "Microsoft Edge", "firefox.exe": "Firefox",
                "brave.exe": "Brave", "opera.exe": "Opera", "opera_gx.exe": "Opera GX", "vivaldi.exe": "Vivaldi"}
RAM_NAMES = {"discord.exe": "Discord", "steam.exe": "Steam", "steamwebhelper.exe": "Steam (web helper)",
             "spotify.exe": "Spotify", "ms-teams.exe": "Microsoft Teams", "teams.exe": "Microsoft Teams",
             "code.exe": "Visual Studio Code", "whatsapp.exe": "WhatsApp", "whatsapp.root.exe": "WhatsApp",
             "epicgameslauncher.exe": "Epic Games Launcher", "obs64.exe": "OBS Studio",
             "onedrive.exe": "OneDrive", "outlook.exe": "Outlook", "olk.exe": "Outlook", "winword.exe": "Word",
             "excel.exe": "Excel", "powerpnt.exe": "PowerPoint", "photoshop.exe": "Photoshop",
             "battle.net.exe": "Battle.net", "riotclientservices.exe": "Riot Client",
             "eadesktop.exe": "EA app", "nvcontainer.exe": "NVIDIA background service",
             "nvidia overlay.exe": "NVIDIA Overlay", "widgets.exe": "Windows Widgets",
             "telegram.exe": "Telegram", "slack.exe": "Slack", "zoom.exe": "Zoom"}


def ram_status():
    """RAM in bytes: total, used, available, cached (what Windows keeps as a cache)."""
    m = MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    cached = 0
    try:
        p = PERFORMANCE_INFORMATION()
        p.cb = ctypes.sizeof(p)
        if _psapi.GetPerformanceInfo(ctypes.byref(p), p.cb):
            cached = p.SystemCache * p.PageSize
    except Exception:
        pass
    return {"total": m.ullTotalPhys, "avail": m.ullAvailPhys, "used": m.ullTotalPhys - m.ullAvailPhys,
            "cached": cached}


def _pids():
    n = 2048
    while True:
        arr = (wintypes.DWORD * n)()
        got = wintypes.DWORD()
        if not _psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(got)):
            return []
        if got.value < ctypes.sizeof(arr):
            return list(arr[:got.value // ctypes.sizeof(wintypes.DWORD)])
        n *= 2


def describe_process(exe):
    """(friendly name, kind, note). kind is system / program / self."""
    low = exe.lower()
    if low in ("spx.exe",) or (not FROZEN and low.startswith("python")):
        return "SPX", "self", _("This is SPX")
    if low in RAM_SYSTEM:
        return exe, "system", _("Part of Windows - keep it running")
    if low in RAM_BROWSERS:
        return RAM_BROWSERS[low], "program", _("Every open tab uses RAM - close the tabs you don't need")
    name = RAM_NAMES.get(low) or (exe[:-4] if low.endswith(".exe") else exe)
    return name, "program", _("Close it if you're not using it right now")


def ram_processes():
    """Memory used by each program (all its processes added up), biggest first."""
    groups = {}
    for pid in _pids():
        if pid in (0, 4):
            continue
        h = _k32.OpenProcess(Q_LIMITED | VM_READ, False, pid) or _k32.OpenProcess(Q_LIMITED, False, pid)
        if not h:
            continue
        try:
            pmc = PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(pmc)
            if not _psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                continue
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            path = buf.value if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else ""
        finally:
            _k32.CloseHandle(h)
        exe = os.path.basename(path)
        if not exe:
            continue
        g = groups.setdefault(exe.lower(), {"exe": exe, "ram": 0, "count": 0})
        g["ram"] += pmc.WorkingSetSize
        g["count"] += 1
    out = sorted(groups.values(), key=lambda g: -g["ram"])
    for g in out:
        g["name"], g["kind"], g["note"] = describe_process(g["exe"])
    return out


def _enable_privilege(name):
    tok = wintypes.HANDLE()
    if not _adv.OpenProcessToken(_k32.GetCurrentProcess(), 0x20 | 0x8, ctypes.byref(tok)):
        return False
    try:
        luid = _LUID()
        if not _adv.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
            return False
        tp = _TOKEN_PRIV(1, luid, 2)   # SE_PRIVILEGE_ENABLED
        ctypes.set_last_error(0)
        _adv.AdjustTokenPrivileges(tok, False, ctypes.byref(tp), 0, None, None)
        return ctypes.get_last_error() == 0
    finally:
        _k32.CloseHandle(tok)


def free_ram(admin):
    """Ask every program to give back memory it isn't using right now (EmptyWorkingSet).
    In Deep clean mode also clear Windows' standby list (the memory cache).
    Returns (drop in RAM in use, programs trimmed, standby cleared?, cache bytes cleared)."""
    before = ram_status()
    me = os.getpid()
    trimmed = 0
    for pid in _pids():
        if pid in (0, 4, me):
            continue
        h = _k32.OpenProcess(Q_LIMITED | SET_QUOTA, False, pid)
        if h:
            try:
                if _psapi.EmptyWorkingSet(h):
                    trimmed += 1
            finally:
                _k32.CloseHandle(h)
    standby = False
    if admin and _enable_privilege("SeProfileSingleProcessPrivilege"):
        try:
            cmd = ctypes.c_int(4)       # MemoryPurgeStandbyList
            standby = ctypes.WinDLL("ntdll").NtSetSystemInformation(80, ctypes.byref(cmd), ctypes.sizeof(cmd)) == 0
        except Exception:
            standby = False
    time.sleep(1.5)                    # let Windows move the pages back to the free list
    after = ram_status()
    freed = max(0, before["used"] - after["used"])                        # drop in "RAM in use"
    cache_cleared = max(0, before["cached"] - after["cached"]) if standby else 0
    return freed, trimmed, standby, cache_cleared


def close_program(exe, force=False):
    args = ["taskkill", "/IM", exe] + (["/F"] if force else [])
    return subprocess.run(args, capture_output=True, creationflags=NO_WINDOW).returncode == 0
