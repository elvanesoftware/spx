"""Recycle Bin, junk categories (what each cleaner empties), scanning and cleaning them, logs.

Part of SPX, moved out of spx.py. See spxlib/__init__.py for how names are shared."""
import ctypes
import datetime
import glob
import os
import stat
import time
from ctypes import wintypes

import spx as S
from spx import _, DAY, inside, j, LOCAL, norm, PROGRAMDATA, REPARSE_POINT, ROAMING, TEMP, walk_files, WINDIR


# ------------------------------------------------------------- recycle bin
class SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_longlong),
                ("i64NumItems", ctypes.c_longlong)]


def recycle_bin_info():
    info = SHQUERYRBINFO(ctypes.sizeof(SHQUERYRBINFO), 0, 0)
    if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) == 0:
        return info.i64Size, info.i64NumItems
    return 0, 0


def empty_recycle_bin():
    # SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
    return ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 7) in (0, -2147418113)


class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]


def still_safe_to_remove(path, expect_dir=None):
    """Checked again right before anything is recycled: the item must still exist, still be the
    same kind (file or folder), must not have become a link/junction, and must not be a protected
    or must-keep folder. Anything that changed since the scan is refused."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if getattr(st, "st_file_attributes", 0) & REPARSE_POINT:
        return False
    is_dir = stat.S_ISDIR(st.st_mode)
    if expect_dir is not None and is_dir != expect_dir:
        return False
    p = os.path.abspath(path)
    if len(p.rstrip("\\")) <= 2:            # a whole drive
        return False
    return not (S.is_protected(p) or S.is_core_folder(p) or S.is_excluded(p))


def send_to_recycle_bin(path, expect_dir=None):
    # FO_DELETE=3; FOF_ALLOWUNDO|FOF_NOCONFIRMATION|FOF_SILENT|FOF_NOERRORUI|FOF_WANTNUKEWARNING
    # (the last flag makes Windows ask first if something is too big for the Recycle Bin)
    if not still_safe_to_remove(path, expect_dir):
        return False
    op = SHFILEOPSTRUCTW(None, 3, os.path.abspath(path) + "\0", None,
                         0x40 | 0x10 | 0x04 | 0x400 | 0x4000, False, None, None)
    return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not op.fAnyOperationsAborted


# -------------------------------------------------------------- categories
CHROMIUM_USER_DATA = (("Google", "Chrome"), ("Microsoft", "Edge"), ("BraveSoftware", "Brave-Browser"),
                      ("Vivaldi",))
BROWSER_PROCS = ["chrome.exe", "msedge.exe", "brave.exe", "opera.exe", "opera_gx.exe", "vivaldi.exe", "firefox.exe"]


def browser_profiles(sub=""):
    """Profile folders of Chromium browsers (Default, Profile 1...) - optionally a sub-folder like 'Network'."""
    found = []
    for parts in CHROMIUM_USER_DATA:
        base = j(LOCAL, *parts, "User Data")
        for prof in glob.glob(j(base, "Default")) + glob.glob(j(base, "Profile *")):
            found.append(j(prof, sub) if sub else prof)
    for prof in (glob.glob(j(ROAMING, "Opera Software", "Opera Stable")) +
                 glob.glob(j(ROAMING, "Opera Software", "Opera GX Stable"))):
        found.append(j(prof, sub) if sub else prof)
    return found


def chromium_dirs(base, profiles=True):
    """Cache folders of a Chromium-based browser or app (Chrome, Edge, Discord, Teams...)."""
    pattern = j(base, "*") if profiles else base
    dirs = []
    for sub in ("Cache", "Code Cache", "GPUCache"):
        dirs += glob.glob(j(pattern, sub))
    return dirs


class Category:
    def __init__(self, key, name, roots, note="", min_age=0, admin=False, process=(),
                 default=True, auto=True, prune=False, pick=()):
        self.key, self.name, self.roots_fn, self.note = key, name, roots, note
        self.pick = tuple(pick)     # if set: only these exact file names in each root (not the whole folder)
        self.min_age, self.admin, self.process = min_age, admin, tuple(process)
        self.default = default      # ticked when the window opens
        self.auto = auto            # included in weekly auto-clean
        self.prune = prune          # remove sub-folders left empty
        self.files, self.size, self.skipped_reason = [], 0, ""

    def roots(self):
        found = sorted({norm(r) for r in self.roots_fn() if r and os.path.isdir(r)})
        if self.pick:               # exact files per folder: nested folders can't double count
            return found
        # drop folders nested inside another root so no file is counted twice
        return [r for r in found if not any(inside(r, other) for other in found if other != r)]

    def present(self):
        return self.key == "recycle" or bool(self.roots())


def make_categories(only_present=True):
    cats = [
        Category("utemp", _("Your temporary files"), lambda: [TEMP],
                 _("Older than 24 h only"), min_age=DAY, prune=True),
        Category("wtemp", _("Windows temporary files"), lambda: [j(WINDIR, "Temp")],
                 _("Older than 24 h, needs admin"), min_age=DAY, admin=True, prune=True),
        Category("dumps", _("Crash dumps & error reports"), lambda: [
            j(LOCAL, "CrashDumps"), j(LOCAL, "Microsoft", "Windows", "WER"),
            j(PROGRAMDATA, "Microsoft", "Windows", "WER")], _("Leftovers from crashed programs")),
        Category("chrome", _("Google Chrome cache"),
                 lambda: S.chromium_dirs(j(LOCAL, "Google", "Chrome", "User Data")),
                 _("Close Chrome first"), process=["chrome.exe"]),
        Category("edge", _("Microsoft Edge cache"),
                 lambda: S.chromium_dirs(j(LOCAL, "Microsoft", "Edge", "User Data")),
                 _("Close Edge first"), process=["msedge.exe"]),
        Category("firefox", _("Firefox cache"),
                 lambda: glob.glob(j(LOCAL, "Mozilla", "Firefox", "Profiles", "*", "cache2")),
                 _("Close Firefox first"), process=["firefox.exe"]),
        Category("brave", _("Brave cache"),
                 lambda: S.chromium_dirs(j(LOCAL, "BraveSoftware", "Brave-Browser", "User Data")),
                 _("Close Brave first"), process=["brave.exe"]),
        Category("opera", _("Opera / Opera GX cache"), lambda: S.chromium_dirs(j(LOCAL, "Opera Software")),
                 _("Close Opera first"), process=["opera.exe"]),
        Category("discord", _("Discord cache"), lambda: S.chromium_dirs(j(ROAMING, "discord"), False),
                 _("Close Discord first"), process=["discord.exe"]),
        Category("teams", _("Microsoft Teams cache"), lambda: S.chromium_dirs(
            j(LOCAL, "Packages", "MSTeams_8wekyb3d8bbwe", "LocalCache", "Microsoft", "MSTeams", "EBWebView"))
            + S.chromium_dirs(j(ROAMING, "Microsoft", "Teams"), False),
            _("Close Teams first"), process=["ms-teams.exe", "teams.exe"]),
        Category("office", _("Microsoft Office add-in cache"),
                 lambda: glob.glob(j(LOCAL, "Microsoft", "Office", "*", "Wef")),
                 _("Downloaded again when needed, close Office first"),
                 process=["winword.exe", "excel.exe", "powerpnt.exe", "outlook.exe", "onenote.exe"]),
        Category("adobe", _("Adobe media cache"), lambda: [j(ROAMING, "Adobe", "Common", "Media Cache Files"),
                                                        j(ROAMING, "Adobe", "Common", "Media Cache")],
                 _("Premiere, After Effects etc. rebuild it (slower once). Projects are never touched"),
                 process=["adobe premiere pro.exe", "afterfx.exe", "adobe media encoder.exe", "audition.exe",
                          "photoshop.exe", "adobe premiere rush.exe"], default=False, auto=False),
        Category("bhistory", _("Browser history (Chrome, Edge, Brave, Opera, Vivaldi)"), lambda: S.browser_profiles(),
                 _("Privacy: the list of sites you visited. Bookmarks and passwords are kept. Close browsers first"),
                 process=BROWSER_PROCS, default=False, auto=False,
                 pick=["History", "History-journal", "Visited Links", "Top Sites", "Top Sites-journal",
                       "Shortcuts", "Shortcuts-journal"]),
        Category("bcookies", _("Browser cookies (all browsers)"),
                 lambda: S.browser_profiles() + S.browser_profiles("Network")
                 + glob.glob(j(ROAMING, "Mozilla", "Firefox", "Profiles", "*")),
                 _("Privacy: signs you OUT of every website. Bookmarks and passwords are kept. Close browsers first"),
                 process=BROWSER_PROCS, default=False, auto=False,
                 pick=["Cookies", "Cookies-journal", "cookies.sqlite", "cookies.sqlite-wal", "cookies.sqlite-shm"]),
        Category("spotify", _("Spotify cache"), lambda: [j(LOCAL, "Spotify", "Data"),
                                                      j(LOCAL, "Spotify", "Browser", "Cache")],
                 _("Also removes songs downloaded for offline listening"), process=["spotify.exe"],
                 default=False, auto=False),
        Category("steam", _("Steam web cache"), lambda: [j(LOCAL, "Steam", "htmlcache")],
                 _("Store pages cache, close Steam first"), process=["steam.exe", "steamwebhelper.exe"]),
        Category("roblox", _("Roblox old updates & logs"), lambda: [j(LOCAL, "Roblox", "Downloads"),
                                                                 j(LOCAL, "Roblox", "logs")],
                 _("Old update downloads, close Roblox first"),
                 process=["robloxplayerbeta.exe", "robloxstudiobeta.exe", "robloxplayerlauncher.exe"]),
        Category("epic", _("Epic Games Launcher cache"), lambda: glob.glob(j(LOCAL, "EpicGamesLauncher", "Saved", "webcache*"))
                 + [j(LOCAL, "EpicGamesLauncher", "Saved", "Logs")],
                 _("Store pages cache, close Epic first"), process=["epicgameslauncher.exe"]),
        Category("vscode", _("VS Code cache"), lambda: S.chromium_dirs(j(ROAMING, "Code"), False)
                 + [j(ROAMING, "Code", "CachedData")], _("Close VS Code first"), process=["code.exe"]),
        Category("shaders", _("Graphics shader cache"), lambda: [
            j(LOCAL, "D3DSCache"), j(LOCAL, "NVIDIA", "DXCache"), j(LOCAL, "NVIDIA", "GLCache"),
            j(LOCAL, "AMD", "DxCache"), j(LOCAL, "AMD", "GLCache")],
                 _("Rebuilt automatically, games may load slower once")),
        Category("devcache", _("Developer caches (pip, npm)"), lambda: [
            j(LOCAL, "pip", "Cache"), j(LOCAL, "npm-cache")], _("Downloaded again when needed")),
        Category("wupdate", _("Windows Update downloads"),
                 lambda: [j(WINDIR, "SoftwareDistribution", "Download")],
                 _("Already installed updates, needs admin"), admin=True),
        Category("wlogs", _("Old Windows log files"), lambda: [j(WINDIR, "Logs")],
                 _("Older than 7 days, needs admin"), min_age=7 * DAY, admin=True),
        Category("recycle", _("Recycle Bin"), lambda: [],
                 _("Deleted forever - check it first!"), default=False, auto=False),
    ]
    if S.STORE:                 # the Store build has no administrator mode, so it doesn't offer what needs it
        cats = [c for c in cats if not c.admin]
    return [c for c in cats if c.present()] if only_present else cats


def scan_category(cat, admin, procs):
    cat.files, cat.size, cat.skipped_reason = [], 0, ""
    if cat.key == "recycle":
        size, count = recycle_bin_info()
        cat.size, cat.files = size, [None] * count
        return
    if cat.admin and not admin:
        cat.skipped_reason = _("Needs admin")
    running = [p for p in cat.process if p in procs]
    if running:
        cat.skipped_reason = _("{running} is running - close it").format(running=running[0])
    now = time.time()
    for root in cat.roots():
        if cat.pick:
            for name in cat.pick:
                path = j(root, name)
                try:
                    st = os.lstat(path)
                except OSError:
                    continue
                if not os.path.isfile(path) or S.is_excluded(path):
                    continue
                cat.files.append((root, path))
                cat.size += st.st_size
            continue
        for path, size, mtime in walk_files(root):
            if cat.min_age and now - mtime < cat.min_age:
                continue
            cat.files.append((root, path))
            cat.size += size


def delete_files(pairs, log, min_age=0, prune=False, progress=None, label=""):
    """pairs = [(root, path)]. Deletes each path if it is still inside root.
    Returns (freed_bytes, deleted, failed)."""
    freed = deleted = failed = 0
    now = time.time()
    for i, (root, path) in enumerate(pairs):
        if progress and i % 200 == 0:
            progress(f"{label}: {i:,}/{len(pairs):,}")
        try:
            if not inside(path, root) or S.is_excluded(path):
                continue
            st = os.lstat(path)
            if getattr(st, "st_file_attributes", 0) & REPARSE_POINT:
                continue
            if min_age and now - st.st_mtime < min_age:
                continue
            os.remove(path)
            freed += st.st_size
            deleted += 1
            log.write(f"{path}\t{st.st_size}\n")
        except OSError:
            failed += 1  # file in use or no permission - simply skip it
    if prune:
        # remove folders left empty by the deletions (never the root folders themselves)
        dirs = {(root, os.path.dirname(path)) for root, path in pairs}
        for root, d in sorted(dirs, key=lambda x: -len(x[1])):
            while inside(d, root):
                try:
                    os.rmdir(d)  # only succeeds if the folder is empty
                except OSError:
                    break
                d = os.path.dirname(d)
    return freed, deleted, failed


def clean_category(cat, log, progress=None):
    if cat.key == "recycle":
        size = cat.size
        ok = empty_recycle_bin()
        log.write(f"[Recycle Bin] emptied: {ok}\n")
        return (size if ok else 0), (len(cat.files) if ok else 0), (0 if ok else 1)
    return delete_files(cat.files, log, cat.min_age, cat.prune, progress, cat.name)


def open_log(prefix="clean"):
    os.makedirs(S.LOG_DIR, exist_ok=True)
    name = datetime.datetime.now().strftime(f"{prefix}_%Y-%m-%d_%H-%M-%S.log")
    return open(j(S.LOG_DIR, name), "w", encoding="utf-8")
