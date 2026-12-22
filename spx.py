"""SPX - Scan · Purge · eXpand
A disk space analyser, junk cleaner, RAM cleaner and startup manager for Windows.

Safety rules:
  * Nothing is deleted without a confirmation (except weekly auto-clean, which the
    user switches on, and which only removes caches and temp files).
  * Every folder and file is labelled: System / Program / App data / Junk / Your files.
    System files can never be deleted from SPX.
  * Junctions / symbolic links are never followed.
  * Temp files younger than 24 hours and caches of running apps are left alone.
  * Personal files only go to the Recycle Bin (undoable).
  * Everything removed is written to a log file.

Command line:
  SPX.exe                 open the app (offers to install itself when run from elsewhere)
  SPX.exe --install       install silently for the current user
  SPX.exe --uninstall     remove SPX
  SPX.exe --auto          silent clean of safe caches, at most once a week
  SPX.exe --check-update  daily: notify about (or install) a new SPX version
  py spx.py --scan        text report only, deletes nothing (developer use)
"""
import ctypes
import datetime
import glob
import hashlib
import json
import os
import platform
import queue
import shutil
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import winreg
from ctypes import wintypes

sys.modules.setdefault("spx", sys.modules[__name__])   # spxlib modules do `import spx`: same module, never a 2nd copy

APP_NAME = "SPX"
APP_LONG = "SPX - Scan · Purge · eXpand"
APP_VERSION = "2.11.1"
PUBLISHER = "Elvane Software"
FEEDBACK_EMAIL = "support@spxclean.com"
CONSENT_VERSION = 2   # 2 = the stats question also covers error reports (2.9.1+); errors need this

ENV = os.environ
LOCAL = ENV.get("LOCALAPPDATA", "")
ROAMING = ENV.get("APPDATA", "")
WINDIR = ENV.get("WINDIR", r"C:\Windows")
SYSDRIVE = ENV.get("SystemDrive", "C:") + "\\"
PROGRAMDATA = ENV.get("ProgramData", r"C:\ProgramData")
PROGFILES = ENV.get("ProgramFiles", r"C:\Program Files")
PROGFILES86 = ENV.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
TEMP = ENV.get("TEMP", "")
HOME = ENV.get("USERPROFILE", "")
DAY = 86400
REPARSE_POINT = 0x400
NO_WINDOW = 0x08000000
FROZEN = getattr(sys, "frozen", False)
if FROZEN:
    # every SPX this one starts (restart after Theme/Language, Deep clean mode, updates) must unpack its own files:
    # otherwise it reuses this one's temp folder, which Windows deletes when this one closes -> "couldn't read sv.tcl"
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
# 2.11+: one-folder build - SPX.exe sits next to its _internal folder (delivered by SPX-Setup.exe) instead of
# unpacking itself to the temp folder on every start
ONEDIR = FROZEN and os.path.normcase(os.path.dirname(getattr(sys, "_MEIPASS", "") or "?")) == \
    os.path.normcase(os.path.dirname(sys.executable))


def store_family():
    """The package family name when SPX runs from its Microsoft Store (MSIX) package, else ''."""
    try:
        n = ctypes.c_uint32(0)
        # ERROR_INSUFFICIENT_BUFFER (122) = we have a package identity; APPMODEL_ERROR_NO_PACKAGE (15700) = we don't
        if ctypes.windll.kernel32.GetCurrentPackageFamilyName(ctypes.byref(n), None) != 122:
            return ""
        buf = ctypes.create_unicode_buffer(n.value)
        return buf.value if ctypes.windll.kernel32.GetCurrentPackageFamilyName(ctypes.byref(n), buf) == 0 else ""
    except (AttributeError, OSError):
        return ""


# Store mode: the Microsoft Store installs, updates and removes SPX, so SPX doesn't do it itself. Its .exe lives in
# a folder that changes with every update, so anything that starts SPX later (weekly task, restart after
# Theme / Language) uses the app's command alias instead (declared in store/AppxManifest.xml).
# It also never asks for administrator rights there (no Deep clean mode), and leaves out what only works with them or
# with changes to other programs' registry entries: Microsoft doesn't allow those capabilities (store/README.md).
STORE_FAMILY = store_family() if FROZEN else os.environ.get("SPX_TEST_STORE", "")     # env: dev testing
STORE = bool(STORE_FAMILY)

INSTALL_DIR = os.path.join(LOCAL, "Programs", APP_NAME)   # standard per-user program folder
INSTALLED_EXE = os.path.join(INSTALL_DIR, "SPX.exe")
if STORE:       # settings, stats and logs live in the package's own folder: Windows removes them with the app
    INSTALL_DIR = os.path.join(LOCAL, "Packages", STORE_FAMILY, "LocalCache", APP_NAME)
LOG_DIR = os.path.join(INSTALL_DIR, "logs")
AUTO_STAMP = os.path.join(INSTALL_DIR, "last_auto_clean.txt")
TASK_NAME = "SPX weekly clean"
UPDATE_TASK = "SPX update check"         # daily: tells the user about a new version (2.11+)
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\SPX"
LEGACY_DIR = os.path.join(LOCAL, "JunkCleaner")          # version 1 ("Junk Cleaner")
OLD_SPX_DIR = os.path.join(LOCAL, APP_NAME)                # SPX 2.0 install folder
LEGACY_TASK = "JunkCleaner weekly clean"

# Folders SPX will never delete or recycle anything from (except known junk sub-folders).
PROTECTED = [os.path.normcase(p) for p in (WINDIR, PROGFILES, PROGFILES86, PROGRAMDATA)]
PROTECTED_FILES = {"pagefile.sys", "hiberfil.sys", "swapfile.sys", "ntuser.dat", "bootmgr"}


# ---------------------------------------------------------------- helpers
def j(*parts):
    return os.path.join(*parts)


def resource(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return j(base, name)


# ---------------------------------------------------------------- languages
# Every text the user sees goes through _("English text"). The translations are in lang/<code>.json
# ({"English text": "translation"}); anything missing there is shown in English.
# Texts with {name} fields are filled in with .format(name=...) AFTER translating, so word order can change.
LANGUAGES = [("en", "English"), ("ro", "Română"), ("es", "Español"), ("pt-BR", "Português (Brasil)"),
             ("fr", "Français"), ("de", "Deutsch"), ("it", "Italiano"), ("nl", "Nederlands"), ("pl", "Polski"),
             ("ru", "Русский"), ("uk", "Українська"), ("tr", "Türkçe"), ("ar", "العربية"), ("hi", "हिन्दी"),
             ("id", "Bahasa Indonesia"), ("vi", "Tiếng Việt"), ("ja", "日本語"), ("ko", "한국어"),
             ("zh-CN", "简体中文"), ("zh-TW", "繁體中文")]
RTL_LANGUAGES = {"ar"}
# Windows primary language ids (low 10 bits of a LANGID) -> SPX language
_WIN_LANGS = {0x09: "en", 0x18: "ro", 0x0A: "es", 0x16: "pt-BR", 0x0C: "fr", 0x07: "de", 0x10: "it", 0x13: "nl",
              0x15: "pl", 0x19: "ru", 0x22: "uk", 0x1F: "tr", 0x01: "ar", 0x39: "hi", 0x21: "id", 0x2A: "vi",
              0x11: "ja", 0x12: "ko"}
_lang = {"code": None, "texts": {}}


def is_icon(word):
    """True for an emoji / symbol used as an icon in front of a label ('🧹', 'ℹ'), not for a word."""
    import unicodedata
    return bool(word) and len(word) <= 3 and (unicodedata.category(word[0]) == "So" or word[0] == "ℹ")


def tab_row_width(notebook, texts):
    """Width in pixels a row of notebook tabs with these names needs, as Tk itself draws them (icons included):
    a hidden empty notebook with the same tabs is asked for its requested width."""
    from tkinter import ttk
    probe = ttk.Notebook(notebook.master)
    try:
        for text in texts:
            probe.add(ttk.Frame(probe, width=1, height=1), text=text)
        probe.update_idletasks()
        return probe.winfo_reqwidth()
    finally:
        probe.destroy()


def windows_language():
    """The SPX language closest to Windows' display language (English if SPX doesn't have it)."""
    try:
        lid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
    except Exception:
        return "en"
    if lid & 0x3FF == 0x04:                      # Chinese: Taiwan, Hong Kong, Macao -> Traditional
        return "zh-TW" if lid in (0x0404, 0x0C04, 0x1404) else "zh-CN"
    return _WIN_LANGS.get(lid & 0x3FF, "en")


def chosen_language():
    """The language code from settings ("auto" or missing = same as Windows)."""
    code = load_json(SETTINGS_FILE).get("language", "auto")
    return code if code in dict(LANGUAGES) else windows_language()


def set_language(code):
    texts = {}
    if code != "en":
        try:
            with open(resource(j("lang", code + ".json")), encoding="utf-8") as f:
                texts = {k: v for k, v in json.load(f).items() if isinstance(v, str) and v}
        except (OSError, ValueError):
            texts = {}
    _lang["code"], _lang["texts"] = code, texts


def _(text):
    """Translate a text the user will see."""
    if _lang["code"] is None:
        set_language(chosen_language())
    t = _lang["texts"].get(text)
    if t is None:
        return text
    # right-to-left languages: Windows draws a Tk line left-to-right, so "SPX", numbers and units land in the wrong
    # place. A right-to-left embedding (RLE ... PDF) around each line puts them in Arabic reading order.
    if _lang["code"] in RTL_LANGUAGES:
        return "\n".join("\u202b" + line + "\u202c" for line in t.split("\n"))
    return t


def N_(text):
    """Marks a text for translation where it is defined; _() translates it where it is shown."""
    return text


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1000 or unit == "TB":     # 1000-1023 MB reads as "1.0 GB", not "1000.0 MB"
            s = f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
            # in Arabic text keep "6.5 GB" together, left to right (LRE ... PDF)
            return "‪" + s + "‬" if _lang["code"] in RTL_LANGUAGES else s
        n /= 1024


def running_processes():
    try:
        out = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True,
                             text=True, creationflags=NO_WINDOW).stdout
        return {line.split('","')[0].strip('"').lower() for line in out.splitlines() if line}
    except Exception:
        return set()


def walk_files(root, errors=None, skip_excluded=True):
    """Yield (path, size, mtime) for every file under root, never following links.
    Folders Windows won't let SPX read are added to `errors` (if given).
    Folders the user excluded are skipped (except when only measuring)."""
    try:
        if os.path.islink(root) or getattr(os.lstat(root), "st_file_attributes", 0) & REPARSE_POINT:
            return      # the folder itself is a junction/link to somewhere else - don't touch what it points to
    except OSError:
        return
    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            if errors is not None:
                errors.append(folder)
            continue
        for e in entries:
            try:
                if e.is_symlink():
                    continue
                st = e.stat(follow_symlinks=False)
                if getattr(st, "st_file_attributes", 0) & REPARSE_POINT:
                    continue
                if skip_excluded and EXCLUDED and is_excluded(e.path):
                    continue
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                elif not getattr(st, "st_file_attributes", 0) & 0x00441000:   # online-only: takes no space here
                    yield e.path, st.st_size, st.st_mtime
            except OSError:
                continue


def norm(p):
    return os.path.normcase(os.path.abspath(p))


def inside(path, root):
    return norm(path).startswith(norm(root).rstrip("\\") + "\\")


STORE_ALIAS = os.path.join(LOCAL, "Microsoft", "WindowsApps", "spxclean.exe")


def launcher_exe():
    """The .exe that other programs (Task Scheduler, Explorer) should start for SPX."""
    return STORE_ALIAS if STORE else INSTALLED_EXE


def self_command(*args):
    """Command line that starts this program again (as .exe or as script)."""
    if STORE:
        return [STORE_ALIAS, *args]
    if FROZEN:
        return [sys.executable, *args]
    exe = sys.executable
    gui = j(os.path.dirname(exe), "pythonw.exe")
    return [gui if os.path.exists(gui) else exe, os.path.abspath(__file__), *args]


def known_folder(csidl):
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
    return buf.value


DESKTOP = known_folder(0x10)        # CSIDL_DESKTOPDIRECTORY
START_MENU = known_folder(0x02)     # CSIDL_PROGRAMS


from spxlib.cleaning import (  # Recycle Bin, junk categories (what each cleaner empties), scanning and
    BROWSER_PROCS, CHROMIUM_USER_DATA, Category, SHFILEOPSTRUCTW, SHQUERYRBINFO, browser_profiles, chromium_dirs,
    clean_category, delete_files, empty_recycle_bin, make_categories, open_log, recycle_bin_info, scan_category,
    send_to_recycle_bin, still_safe_to_remove)


from spxlib.rules import (  # Classification rules: what a folder or file is (System / Program / App
    JUNK_SEGMENTS, KINDS, KIND_ORDER, OLD_WINDOWS_TEXT, USER_DIRS, classify, junk_roots)


from spxlib.diskusage import (  # Measuring drives and folders, treemap layout, big files, duplicates, e
    ARCHIVE_EXT, CLOUD_ONLY, CLOUD_TAG, EXCLUDED, FILE_TYPES, INSTALLER_EXT, _file_hash, file_type, find_big_files,
    find_duplicates, find_empty_folders, find_old_installers, is_cloud, is_core_folder, is_empty_tree, is_excluded,
    is_protected, list_children, list_drives, load_exclusions, make_online_only, measure_tree, squarify_rects,
    start_geometry, walk_files_cloud)


from spxlib.oldwindows import (  # Removing the old Windows (Windows.old) and restarting SPX as administr
    OLD_WIN, OLD_WIN_HANDLERS, OLD_WIN_LOG_PREFIX, PERSONAL_DIRS, SAGE_ID, SHELLEXECUTEINFOW, VOLUME_CACHES,
    latest_old_windows_log, old_windows_info, remove_old_windows, run_self_as_admin)


from spxlib.programs import (  # Installed programs and Store apps: listing, Safe/Careful/Keep verdicts
    FILETIME_EPOCH, HARDWARE_PUBLISHERS, LEFTOVER_DENY, PROGRAM_RULES, PROG_VERDICTS, SAFE_TEXT, SECURITY_WORDS,
    SKIP_EXE_WORDS, STORE_APPS_PS, UNINSTALL_PATH, _plain_name, classify_program, create_restore_point,
    find_leftovers, installed_programs, is_leftover_entry, last_used_map, program_exes, remove_leftover_entry,
    run_uninstaller, signature_info, store_apps, uninstaller_exe, when_text)


# --------------------------------------------------------- weekly auto-clean
def task_exists(name=None):
    r = subprocess.run(["schtasks", "/query", "/tn", name or TASK_NAME], capture_output=True,
                       creationflags=NO_WINDOW)
    return r.returncode == 0


def set_auto_task(on):
    if on:
        tr = subprocess.list2cmdline(self_command("--auto"))
        # runs daily; SPX itself only cleans if 7 days have passed,
        # so a missed day (PC off) is caught up the next time
        args = ["schtasks", "/create", "/f", "/tn", TASK_NAME, "/sc", "daily", "/st", "13:00", "/tr", tr]
    else:
        args = ["schtasks", "/delete", "/f", "/tn", TASK_NAME]
    r = subprocess.run(args, capture_output=True, text=True, creationflags=NO_WINDOW)
    return r.returncode == 0, (r.stderr or r.stdout).strip()


# ------------------------------------------------ settings & personal all-time stats
SETTINGS_FILE = j(INSTALL_DIR, "settings.json")
STATS_FILE = j(INSTALL_DIR, "stats.json")
_file_lock = threading.Lock()
_unread = set()          # files that stayed locked when SPX last tried to read them (see save_json)


def _patiently(action):
    """Windows locks a file for a moment while another SPX (or an antivirus) uses it: try again for up to a second."""
    for wait in (0.01, 0.02, 0.05, 0.1, 0.2, 0.3, 0.3):
        try:
            return action()
        except PermissionError:
            time.sleep(wait)
    return action()


def load_json(path):
    def read():
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    try:
        data = _patiently(read)
    except PermissionError:
        _unread.add(path)
        return {}
    except (OSError, ValueError):
        data = {}
    _unread.discard(path)
    return data if isinstance(data, dict) else {}


def save_json(path, data):
    """Returns True if it was saved. A locked file never stops SPX, and a file SPX couldn't read just before is
    never overwritten: `data` would be missing everything that was in it."""
    if path in _unread:
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"         # its own file per SPX: two open at once used to crash here
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        _patiently(lambda: os.replace(tmp, path))
        return True
    except PermissionError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        return False


def get_settings():
    with _file_lock:
        s = load_json(SETTINGS_FILE)
        if "install_id" not in s:            # random, anonymous - says nothing about the person or PC
            s["install_id"] = str(uuid.uuid4())
            save_json(SETTINGS_FILE, s)
        return s


def set_setting(key, value):
    with _file_lock:
        s = load_json(SETTINGS_FILE)
        s[key] = value
        save_json(SETTINGS_FILE, s)


SCANS_FILE = j(INSTALL_DIR, "scan_history.json")


def save_scan(root, sizes, kinds, used):
    """Remember this scan (folders over 50 MB, 3 levels deep) so the next one can show what grew.
    Kept on this PC only; About → 'Forget scan history' deletes it."""
    root = norm(root).rstrip("\\")
    depth0 = root.count("\\")
    keep = {k: v for k, v in sizes.items() if v >= 50 * 2 ** 20 and norm(k).rstrip("\\").count("\\") - depth0 <= 3}
    with _file_lock:
        h = load_json(SCANS_FILE)
        prev = h.get(root)
        h[root] = {"time": time.time(), "used": used, "kinds": kinds, "sizes": keep}
        save_json(SCANS_FILE, h)
    return prev


def scan_growth(prev, sizes, root):
    """[(path, change)] biggest growth first, deepest folder that explains it."""
    if not prev:
        return []
    old = prev.get("sizes", {})
    out = []
    for p, before in old.items():
        now = sizes.get(p)
        if now is not None and abs(now - before) >= 100 * 2 ** 20 and norm(p).rstrip("\\") != norm(root).rstrip("\\"):
            out.append((p, now - before))
    out.sort(key=lambda x: -x[1])
    # drop a parent when one of its children already explains most of its growth
    final = []
    for p, d in out:
        if d > 0 and any(q.startswith(p.rstrip("\\") + "\\") and dq >= d * 0.7 for q, dq in out):
            continue
        final.append((p, d))
    return final


from spxlib.spacehistory import (  # Space history ('Where did my space go?'), scan growth and disk health.
    SPACE_FILE, SPACE_MIN, compare_folders, drive_health, explain_changes, recent_changes, record_space,
    snapshot_due, space_days, take_snapshot)


def add_stats(**amounts):
    """Add to the personal all-time stats kept on this PC only."""
    with _file_lock:
        s = load_json(STATS_FILE)
        s.setdefault("first_use", time.time())
        for key, value in amounts.items():
            if key == "biggest_clean":
                s[key] = max(s.get(key, 0), value)
            else:
                s[key] = s.get(key, 0) + value
        save_json(STATS_FILE, s)


def get_stats():
    with _file_lock:
        return load_json(STATS_FILE)


from spxlib.telemetry import (  # Anonymous usage stats and error reports (only with consent) and the ow
    EVENTS, SUPABASE_KEY, SUPABASE_URL, _post, fetch_owner_stats, report, stats_server_ready)


from spxlib.updater import (  # Updates from spxclean.com: check (signed version.json), download (SHA-
    UPDATE_REPO, UPDATE_URL, background_update_check, check_for_update, download_update, finish_update, parse_version,
    set_update_task, spx_window_open)


from spxlib.appupdates import (  # App updates: which installed apps have a newer version (winget), updating them
    CAREFUL_IDS, DONE_NEEDS_RESTART, RAPID_IDS, REASONS, SELF_IDS, SOURCES, SYSTEM_IDS, WINGET_STORE_LINK,
    WingetMissing, classify_update, failure_reason, list_updates, parse_upgrade_table, running_apps, running_exes,
    update_app, winget_path)


from spxlib.autoclean import (  # Quick clean and the weekly auto-clean (power, idle and low-space rules
    AUTO_DEFAULTS, SYSTEM_POWER_STATUS, auto_settings, idle_seconds, log_auto_run, notify, on_battery, quick_clean,
    run_auto_clean)


from spxlib.install import (  # Installing and uninstalling SPX: shortcuts, uninstall entry, scheduled
    _com_call, _guid, install, make_shortcut, make_shortcut_native, offer_install, remove_install_dir, remove_legacy,
    shortcut_paths, uninstall)


# ---------------------------------------------------------------------- GUI
from spxlib.ram import (  # RAM cleaner: memory status, processes, freeing RAM, closing programs.
    MEMORYSTATUSEX, PERFORMANCE_INFORMATION, PROCESS_MEMORY_COUNTERS, Q_LIMITED, RAM_BROWSERS, RAM_NAMES, RAM_SYSTEM,
    SET_QUOTA, VM_READ, _LUID, _TOKEN_PRIV, _adv, _enable_privilege, _k32, _pids, _psapi, close_program,
    describe_process, free_ram, ram_processes, ram_status)


from spxlib.startup import (  # Startup apps: the same on/off switch as Task Manager's Startup tab.
    APPROVED_KEY, RUN_KEY, RUN_KEY_32, STARTUP_KEEP, _approved_state, _startup_exe, set_startup, startup_items)


LIGHT_COLOURS = {   # bright colours made for the dark theme -> darker ones that are readable on white
    "#ff6b6b": "#c92a2a", "#ffa94d": "#d9480f", "#f783ac": "#c2255c", "#ffd43b": "#9c6f00", "#51cf66": "#2b8a3e",
    "#a9e34b": "#5c940d", "#63e6be": "#087f5b", "#4dabf7": "#1c7ed6", "#adb5bd": "#495057", "#868e96": "#495057",
    "#9aa4b2": "#57606a", "#c9d1d9": "#24292f", "#6b7280": "#6b7280", "#f6c177": "#b35900", "#4ade80": "#2b8a3e",
    "#74c0fc": "#1971c2",
}
DARK_CANVAS, LIGHT_CANVAS = "#1c1c1c", "#e9ecef"     # chart backgrounds (also the light theme's text colour!)


EXPLORER_KEY = r"Software\Classes\Directory\shell\SPXAnalyse"


def explorer_menu_on():
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, EXPLORER_KEY))
        return True
    except OSError:
        return False


def set_explorer_menu(on):
    """Right-click a folder → 'Analyse with SPX' (this user only, removed again when turned off or uninstalled)."""
    try:
        if on:
            k = winreg.CreateKey(winreg.HKEY_CURRENT_USER, EXPLORER_KEY)
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, _("Analyse with SPX"))
            winreg.SetValueEx(k, "Icon", 0, winreg.REG_SZ, launcher_exe())
            c = winreg.CreateKey(k, "command")
            winreg.SetValueEx(c, "", 0, winreg.REG_SZ, f'"{launcher_exe()}" --analyse-folder "%1"')
            winreg.CloseKey(c)
            winreg.CloseKey(k)
        else:
            for sub in (EXPLORER_KEY + r"\command", EXPLORER_KEY):
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
                except OSError:
                    pass
        return True
    except OSError:
        return False


def windows_uses_light_theme():
    try:
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 1
    except OSError:
        return False


def chosen_theme():
    t = get_settings().get("theme", "dark")
    if t == "system":
        return "light" if windows_uses_light_theme() else "dark"
    return "light" if t == "light" else "dark"


# Error reports carry one number: file * 100000 + line (spx.py is 0). Never reorder this list, only append.
SOURCE_FILES = ("spx.py", "cleaning.py", "rules.py", "diskusage.py", "oldwindows.py", "programs.py", "spacehistory.py",
                "telemetry.py", "updater.py", "autoclean.py", "install.py", "ram.py", "startup.py")


def error_code(frames):
    """The innermost SPX code line in a traceback, as one number for the anonymous error report."""
    for fr in reversed(frames):
        name = os.path.basename(fr.filename)
        if name == "spx" or (name in SOURCE_FILES and (name == "spx.py" or "spxlib" in fr.filename)):
            return SOURCE_FILES.index("spx.py" if name == "spx" else name) * 100000 + fr.lineno
    return 0


def error_place(code):
    """5 -> 'spx.py:5', 300012 -> 'diskusage.py:12' (for the owner tab)."""
    code = int(code or 0)
    f, line = divmod(code, 100000)
    return f"{SOURCE_FILES[f] if f < len(SOURCE_FILES) else '?'}:{line}"


def run_gui():
    import tkinter as tk
    from tkinter import ttk, messagebox, filedialog, font as tkfont
    import sv_ttk
    load_exclusions()
    theme = chosen_theme()
    if theme == "light":            # recolour the shared label colours before any widget uses them
        for d in (KINDS, PROG_VERDICTS):
            for k, v in d.items():
                d[k] = tuple(LIGHT_COLOURS.get(x, x) if isinstance(x, str) and x.startswith("#") else x for x in v)

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SPX.ScanPurgeExpand")
    except Exception:
        pass

    admin = is_admin()
    cats = make_categories()
    checked = {c.key: c.default for c in cats}
    events = queue.Queue()
    busy = {"on": False}

    root = tk.Tk()
    root.geometry(start_geometry(root))
    root.minsize(min(980, root.winfo_screenwidth() - 40), min(600, root.winfo_screenheight() - 120))
    try:
        root.iconbitmap(default=resource("spx.ico"))
    except Exception:
        pass
    sv_ttk.set_theme(theme)

    def pick_language_first():
        """First start: a small welcome window to choose the language, pre-selected from Windows' language."""
        win_code = windows_language()
        names = dict(LANGUAGES)
        root.withdraw()
        win = tk.Toplevel(root)
        win.title("SPX")
        win.resizable(False, False)
        frm = ttk.Frame(win, padding=(28, 24))
        frm.pack(fill="both", expand=True)
        hello = ttk.Label(frm, font=("Segoe UI Semibold", 15))
        hello.pack(anchor="w")
        sub = ttk.Label(frm, wraplength=400, justify="left")
        sub.pack(anchor="w", pady=(6, 14))
        var = tk.StringVar(value=names[win_code])
        box = ttk.Combobox(frm, textvariable=var, values=list(names.values()), state="readonly", width=30, height=21,
                           font=("Segoe UI", 11))
        box.pack(anchor="w")
        ok = ttk.Button(frm, style="Accent.TButton")
        ok.pack(anchor="e", pady=(22, 0))

        def code():
            return next(c for c, n in LANGUAGES if n == var.get())

        def show_texts(e=None):
            set_language(code())
            hello.config(text=_("Welcome to SPX"))
            sub.config(text=_("Choose the language for SPX. You can change it later in the About tab."))
            ok.config(text=_("Continue"))

        def done(e=None):
            set_setting("language", "auto" if code() == win_code else code())   # auto: follows Windows later on
            set_language(code())
            win.destroy()
        box.bind("<<ComboboxSelected>>", show_texts)
        ok.config(command=done)
        win.bind("<Return>", done)
        win.protocol("WM_DELETE_WINDOW", done)
        show_texts()
        win.update_idletasks()
        win.geometry(f"+{(win.winfo_screenwidth() - win.winfo_reqwidth()) // 2}"
                     f"+{(win.winfo_screenheight() - win.winfo_reqheight()) // 3}")
        win.focus_force()
        root.wait_window(win)
        root.deiconify()

    if not get_settings().get("welcomed") and "language" not in get_settings() \
            and load_json(STATS_FILE).get("opens", 0) <= 1:
        pick_language_first()
    if _lang["code"] is None:
        set_language(chosen_language())
    if _lang["code"] == "ja" and "Yu Gothic UI" in tkfont.families(root):
        # Japanese drawn in Segoe UI falls back to a wider font Tk doesn't measure, so tab names got cut off.
        # Windows' own Japanese UI font measures and draws the same.
        for name in tkfont.names(root):
            f = tkfont.nametofont(name, root=root)
            if f.actual("family").startswith("Segoe UI"):
                f.configure(family="Yu Gothic UI")
    for d in (KINDS, PROG_VERDICTS):         # translate the shared labels once (colours stay)
        for k, v in d.items():
            d[k] = tuple(_(x) if isinstance(x, str) and not x.startswith("#") else x for x in v)
    root.title(APP_LONG + (_("  (Administrator)") if admin else "")
               + (_("  (portable)") if FROZEN and not STORE and norm(sys.executable) != norm(INSTALLED_EXE) else ""))
    lc = (lambda c: LIGHT_COLOURS.get(c, c)) if theme == "light" else (lambda c: c)
    style = ttk.Style()
    style.configure("Treeview", rowheight=32)
    style.configure("Title.TLabel", font=("Segoe UI Black", 26))
    style.configure("Tag.TLabel", font=("Segoe UI", 10), foreground=lc("#9aa4b2"))
    style.configure("Big.TLabel", font=("Segoe UI Semibold", 13))
    style.configure("Muted.TLabel", foreground=lc("#9aa4b2"))
    style.configure("Hint.TLabel", foreground=lc("#c9d1d9"), font=("Segoe UI", 10))

    def recolour_for_light(w):
        """Light theme: swap the bright, dark-theme colours used in widgets and list tags for readable ones."""
        try:
            if w.winfo_class() == "Canvas" and str(w.cget("bg")).lower() == DARK_CANVAS:
                w.configure(bg=LIGHT_CANVAS)
            try:
                v = str(w.cget("foreground")).lower()
                if v in LIGHT_COLOURS:
                    w.configure(foreground=LIGHT_COLOURS[v])
            except tk.TclError:
                pass
            if w.winfo_class() == "Treeview":
                for tag in w.tk.splitlist(w.tk.call(w, "tag", "names")):
                    fg = str(w.tag_configure(tag, "foreground") or "").lower()
                    if fg in LIGHT_COLOURS:
                        w.tag_configure(tag, foreground=LIGHT_COLOURS[fg])
        except tk.TclError:
            pass
        for c in w.winfo_children():
            recolour_for_light(c)

    # ---------------- header
    head = ttk.Frame(root, padding=(18, 14, 18, 4))
    head.pack(fill="x")
    try:
        logo = tk.PhotoImage(file=resource("spx_logo.png"))
        ttk.Label(head, image=logo).pack(side="left", padx=(0, 12))
        root._logo = logo
    except Exception:
        pass
    title_box = ttk.Frame(head)
    title_box.pack(side="left")
    ttk.Label(title_box, text="SPX", style="Title.TLabel").pack(anchor="w")
    ttk.Label(title_box, text="SCAN  ·  PURGE  ·  EXPAND", style="Tag.TLabel").pack(anchor="w")

    drive_card = ttk.Frame(head, style="Card.TFrame", padding=(16, 10))
    drive_card.pack(side="right")
    disk_lbl = ttk.Label(drive_card, style="Big.TLabel")
    disk_lbl.pack(anchor="e")
    disk_bar = ttk.Progressbar(drive_card, length=300, maximum=100)
    disk_bar.pack(anchor="e", pady=(6, 0))
    if not admin and not STORE:
        def restart_admin():
            cmd = self_command()
            ctypes.windll.shell32.ShellExecuteW(None, "runas", cmd[0],
                                                subprocess.list2cmdline(cmd[1:]) or None, None, 1)
            root.destroy()
        ttk.Button(head, text=_("🛡  Deep clean mode"), command=restart_admin).pack(side="right", padx=14)

    def refresh_disk():
        total, used, free = shutil.disk_usage(SYSDRIVE)
        disk_lbl.config(text=_("Drive {drive}   {free} free of {total}").format(drive=SYSDRIVE[:2], free=human(free), total=human(total)))
        disk_bar["value"] = used / total * 100
    refresh_disk()
    health_lbl = ttk.Label(drive_card, style="Muted.TLabel", text="")
    health_lbl.pack(anchor="e", pady=(4, 0))
    threading.Thread(target=lambda: events.put(("health", (SYSDRIVE, drive_health(SYSDRIVE)))), daemon=True).start()

    nb = ttk.Notebook(root)
    nb.pack(fill="both", expand=True, padx=18, pady=10)
    buttons = []  # disabled while working
    busy_hooks = []  # called after the busy state changes

    footer = ttk.Frame(root)
    footer.pack(fill="x", side="bottom")
    ttk.Label(footer, text=_("SPX {app_version}  ·  by {publisher}").format(app_version=APP_VERSION, publisher=PUBLISHER), padding=(18, 0, 18, 10),
              foreground="#6e7681", font=("Segoe UI", 9)).pack(side="right")
    status = ttk.Label(footer, padding=(18, 0, 18, 10), style="Muted.TLabel")
    status.pack(fill="x", side="left", expand=True)
    spinner = ttk.Progressbar(root, mode="indeterminate")

    def scrolled_tree(parent, columns, height=None):
        frame = ttk.Frame(parent)
        frame.pack(fill="both", expand=True)
        tv = ttk.Treeview(frame, columns=[c[0] for c in columns], show="headings")
        head_font = tkfont.nametofont("TkHeadingFont")
        for col, title, w, anchor, stretch in columns:
            tv.heading(col, text=title)
            # translated headings can be longer than the English one: widen the column so they aren't cut off
            tv.column(col, width=max(w, head_font.measure(title) + 18), anchor=anchor, stretch=stretch)
        sb = ttk.Scrollbar(frame, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        for k, (_x, _x, colour) in KINDS.items():
            tv.tag_configure(k, foreground=colour)
        return tv

    def show_in_explorer(path):
        if os.path.isdir(path) and not os.path.isfile(path):
            subprocess.Popen(["explorer", path])
        else:
            subprocess.Popen(["explorer", "/select,", path])

    def set_busy(on, msg=""):
        busy["on"] = on
        for b in buttons:
            b.config(state="disabled" if on else "normal")
        if on:
            spinner.pack(fill="x", padx=18, pady=(0, 6), side="bottom", before=footer)
            spinner.start(12)
        else:
            spinner.stop()
            spinner.pack_forget()
        status.config(text=msg)
        update_total()
        update_action()
        for hook in busy_hooks:
            hook()

    # ================= tab 0: home - your PC at a glance + one-click clean
    t_home = ttk.Frame(nb, padding=(24, 22))
    nb.add(t_home, text=_(" 🏠  Home "))
    ttk.Label(t_home, text=_("Your PC at a glance"), style="Big.TLabel").pack(anchor="w")
    cards = ttk.Frame(t_home)
    cards.pack(fill="x", pady=(14, 22))
    home_vals = {}
    home_cards = [("disk", _("💽  Drive C")), ("ram", _("🧠  RAM in use")), ("freed", _("🏆  Freed with SPX"))]
    if not STORE:
        home_cards.append(("apps", _("🔄  App updates")))
    for k, (key, title) in enumerate(home_cards):
        cards.columnconfigure(k, weight=1, uniform="c")
        c = ttk.Frame(cards, style="Card.TFrame", padding=(18, 14))
        c.grid(row=0, column=k, sticky="nsew", padx=(0 if k == 0 else 8, 0 if k == len(home_cards) - 1 else 8))
        ttk.Label(c, text=title, style="Muted.TLabel").pack(anchor="w")
        v = ttk.Label(c, font=("Segoe UI Semibold", 20)); v.pack(anchor="w", pady=(6, 0))
        s = ttk.Label(c, style="Muted.TLabel"); s.pack(anchor="w")
        home_vals[key] = (v, s)
        if key == "apps":                 # the whole card opens Programs → App updates
            for w in (c, *c.winfo_children()):
                w.configure(cursor="hand2")
                w.bind("<Button-1>", lambda e: open_app_updates())
    home_btns = ttk.Frame(t_home)
    home_btns.pack(pady=(6, 10))
    quick_btn = ttk.Button(home_btns, text=_("⚡   Clean my PC"), style="Accent.TButton", padding=(40, 16))
    quick_btn.pack(side="left")
    # Space history sits right next to Clean my PC so it's easy to find
    home_history_btn = ttk.Button(home_btns, text=_("📈  Where did my space go?"), padding=(32, 16))
    home_history_btn.pack(side="left", padx=(14, 0))
    ttk.Label(t_home, style="Muted.TLabel", justify="center", wraplength=760, text=(
        _("One click deletes safe junk (temp files, browser and app caches, crash reports) and frees up RAM. "
        "Your own files and the Recycle Bin are never touched."))).pack()
    ttk.Label(t_home, style="Muted.TLabel", justify="center", text=(
        _("Want to see everything first? Use the Junk cleaner, RAM cleaner and other tabs above."))).pack(pady=(18, 0))

    def refresh_home():
        try:
            tot, used, free = shutil.disk_usage(SYSDRIVE)
            home_vals["disk"][0].config(text=_("{free} free").format(free=human(free)))
            home_vals["disk"][1].config(text=_("of {tot}  ·  {used}% full").format(tot=human(tot), used=used * 100 // tot))
            r = ram_status()
            home_vals["ram"][0].config(text=f"{r['used'] * 100 // r['total']}%")
            home_vals["ram"][1].config(text=_("{used} of {total}").format(used=human(r['used']), total=human(r['total'])))
            st = get_stats()
            home_vals["freed"][0].config(text=human(st.get("bytes_freed", 0) or 0))
            home_vals["freed"][1].config(text=_("{count} cleanups so far").format(count=st.get('cleans', 0) or 0))
            if "apps" in home_vals:
                last = get_settings().get("updates_last")
                if not last:
                    home_vals["apps"][0].config(text="?")
                    home_vals["apps"][1].config(text=_("Click to check your apps"))
                elif last.get("count"):
                    home_vals["apps"][0].config(text=str(last["count"]))
                    home_vals["apps"][1].config(text=_("apps can be updated"))
                else:
                    home_vals["apps"][0].config(text="✔")
                    home_vals["apps"][1].config(text=_("All apps up to date"))
        except Exception:
            pass

    refresh_home()
    nb.bind("<<NotebookTabChanged>>", lambda e: refresh_home() if nb.select() == str(t_home) else None, add="+")

    # ================= tab 1: disk analyser
    t_du = ttk.Frame(nb, padding=12)
    nb.add(t_du, text=_(" 🔍  What's using my space "))

    summary = ttk.Frame(t_du)
    summary.pack(fill="x", pady=(0, 10))
    summary_lbl = ttk.Label(summary, style="Big.TLabel",
                            text=_("Find out exactly what fills your drive - and what you can safely delete."))
    summary_lbl.pack(side="left")
    du_scan_btn = ttk.Button(summary, text=_("Analyse drive {drive}").format(drive=SYSDRIVE[:2]), style="Accent.TButton")
    du_scan_btn.pack(side="right")
    buttons.append(du_scan_btn)
    drive_var = tk.StringVar(value=SYSDRIVE[:2])
    drive_box = ttk.Combobox(summary, textvariable=drive_var, state="readonly", width=5,
                             values=[d[:2] for d in list_drives()],
                             postcommand=lambda: drive_box.config(values=[d[:2] for d in list_drives()]))
    drive_box.pack(side="right", padx=(0, 8))
    ttk.Label(summary, text=_("Drive:")).pack(side="right", padx=(12, 6))

    # coloured legend / breakdown bar
    bar_canvas = tk.Canvas(t_du, height=26, highlightthickness=0, bg="#1c1c1c")
    bar_canvas.pack(fill="x")
    legend = ttk.Frame(t_du)
    legend.pack(fill="x", pady=(6, 4))
    growth_lbl = ttk.Label(t_du, style="Muted.TLabel", text="", justify="left")
    growth_lbl.pack(fill="x", pady=(0, 6))

    nav = ttk.Frame(t_du)
    nav.pack(fill="x", pady=(0, 6))
    up_btn = ttk.Button(nav, text=_("⬆  Up"))
    up_btn.pack(side="left")
    du_path_lbl = ttk.Label(nav, style="Big.TLabel")
    du_path_lbl.pack(side="left", padx=12, fill="x", expand=True)
    du_path_lbl.bind("<Configure>", lambda e: du_path_lbl.configure(wraplength=max(200, e.width)))
    buttons.append(up_btn)
    view_btn = ttk.Button(nav, text=_("▦  Treemap"))
    # buttons get their room first; a long folder path is what gives way
    view_btn.pack(side="right", before=up_btn)
    du_history_btn = ttk.Button(nav, text=_("📈  Space history"))
    du_history_btn.pack(side="right", padx=(0, 8), before=up_btn)

    du = scrolled_tree(t_du, [("size", _("Size"), 95, "e", False), ("bar", "", 150, "w", False),
                              ("pct", "%", 55, "e", False), ("name", _("Name"), 380, "w", True),
                              ("kind", _("Type"), 120, "w", False), ("verdict", _("Can I delete it?"), 210, "w", False)])

    detail = ttk.Frame(t_du, style="Card.TFrame", padding=(14, 10))
    detail.pack(fill="x", pady=(10, 0), side="bottom", before=du.master)
    detail_btns = ttk.Frame(detail)
    detail_btns.pack(side="right", padx=(12, 0))
    detail_left = ttk.Frame(detail)
    detail_left.pack(side="left", fill="x", expand=True)
    detail_title = ttk.Label(detail_left, style="Big.TLabel", text=_("Select something in the list"))
    detail_title.pack(anchor="w")
    detail_text = ttk.Label(detail_left, style="Hint.TLabel", wraplength=760, justify="left",
                            text=_("SPX explains what every folder is and whether removing it is safe."))
    detail_text.pack(anchor="w", pady=(4, 0))
    act_btn = ttk.Button(detail_btns, style="Accent.TButton")
    open_btn = ttk.Button(detail_btns, text=_("Show in Explorer"))
    open_btn.pack(side="left")

    du_state = {"sizes": None, "kinds": {}, "root": os.path.abspath(SYSDRIVE), "cur": None, "total": 0}

    def draw_breakdown():
        bar_canvas.delete("all")
        for w in legend.winfo_children():
            w.destroy()
        kinds = du_state["kinds"]
        total = sum(kinds.values()) or 1
        width = max(bar_canvas.winfo_width(), 400)
        x = 0
        for k in KIND_ORDER:
            v = kinds.get(k, 0)
            if v <= 0:
                continue
            w = v / total * width
            bar_canvas.create_rectangle(x, 0, x + w, 26, fill=KINDS[k][2], width=0)
            x += w
            item = ttk.Frame(legend)
            item.pack(side="left", padx=(0, 12))
            ttk.Label(item, text="■", foreground=KINDS[k][2], font=("Segoe UI", 12)).pack(side="left")
            ttk.Label(item, text=f"{KINDS[k][0]}  {human(v)}").pack(side="left")
    bar_canvas.bind("<Configure>", lambda e: du_state["kinds"] and draw_breakdown())

    def du_show(folder):
        du_state["cur"] = folder
        du.delete(*du.get_children())
        sizes = du_state["sizes"] or {}
        children = list_children(folder, sizes)
        # file sizes are read fresh from disk, folder sizes come from the scan: a folder created or grown since the
        # scan (or one SPX couldn't read then) can have a smaller total than its contents. Never divide by less than
        # the contents, or the bar for one 12 MB file becomes 200 million characters (over 1 GB of RAM).
        total = max(sizes.get(folder, 0), sum(max(c[0], 0) for c in children), 1)
        du_path_lbl.config(text=f"{folder}    {human(sizes.get(folder, 0))}")
        for size, name, path, is_dir in children[:600]:
            kind, _x = classify(path, is_dir)
            frac = min(max(size / total, 0), 1)
            du.insert("", "end", iid=path, tags=(kind,),
                      values=(human(size), "▰" * max(round(frac * 16), 1 if size else 0),
                              f"{frac * 100:.0f}%", ("📁  " if is_dir else "📄  ") + name,
                              KINDS[kind][0], KINDS[kind][1]))
        update_action()
        draw_treemap()

    # ---- treemap view: every box is a file or folder, its area is the space it uses
    tm = tk.Canvas(t_du, highlightthickness=0, bg=DARK_CANVAS if theme == "dark" else LIGHT_CANVAS, cursor="hand2")
    tm_state = {"on": False, "boxes": []}

    def draw_treemap(event=None):
        if not tm_state["on"]:
            return
        tm.delete("all")
        tm_state["boxes"] = []
        folder, sizes = du_state["cur"], du_state["sizes"]
        w, h = tm.winfo_width(), tm.winfo_height()
        if not folder or not sizes or w < 50:
            tm.create_text(w // 2, h // 2, text=_("Press Analyse first."), fill="#868e96", font=("Segoe UI", 12))
            return
        kids = [k for k in list_children(folder, sizes) if k[0] > 0][:150]
        rects = squarify_rects([k[0] for k in kids], 0, 0, w, h)
        total = sizes.get(folder, 0) or 1
        for (size, name, path, is_dir), (x, y, rw, rh) in zip(kids, rects):
            kind = classify(path, is_dir)[0]
            tm.create_rectangle(x + 1, y + 1, x + rw - 1, y + rh - 1, fill=KINDS[kind][2],
                                outline="#000000" if theme == "dark" else "#ffffff", width=2)
            if rw > 70 and rh > 34:
                tm.create_text(x + 8, y + 6, anchor="nw", fill="#111111" if theme == "dark" else "#ffffff",
                               width=rw - 14,
                               font=("Segoe UI Semibold", 10 if rw > 140 else 9),
                               text=("📁 " if is_dir else "") + name + f"\n{human(size)}  ·  {size / total * 100:.0f}%")
            tm_state["boxes"].append((x, y, x + rw, y + rh, path, is_dir, size))

    def box_at(event):
        return next((b for b in tm_state["boxes"] if b[0] <= event.x < b[2] and b[1] <= event.y < b[3]), None)

    def tm_click(event):
        b = box_at(event)
        if b and du.exists(b[4]):
            du.selection_set(b[4])
            du.focus(b[4])
            update_action()

    def tm_double(event):
        b = box_at(event)
        if b and b[5] and du_state["sizes"]:
            du_show(b[4])

    def tm_motion(event):
        b = box_at(event)
        if b:
            kind = classify(b[4], b[5])[0]
            status.config(text=f"{b[4]}   ·   {human(b[6])}   ·   {KINDS[kind][0]}: {KINDS[kind][1]}")
    tm.bind("<Configure>", draw_treemap)
    tm.bind("<Button-1>", tm_click)
    tm.bind("<Double-1>", tm_double)
    tm.bind("<Button-3>", lambda e: up_btn.invoke())
    tm.bind("<Motion>", tm_motion)

    def toggle_view():
        tm_state["on"] = not tm_state["on"]
        if tm_state["on"]:
            du.master.pack_forget()
            tm.pack(fill="both", expand=True, after=nav)
            view_btn.config(text=_("☰  List"))
            status.config(text=_("Treemap: bigger box = more space. Click to select, double-click to go in, "
                               "right-click to go up."))
            root.after(50, draw_treemap)
        else:
            tm.pack_forget()
            du.master.pack(fill="both", expand=True, after=nav)
            view_btn.config(text=_("▦  Treemap"))
    view_btn.config(command=toggle_view)

    def du_measure():
        set_busy(True, _("Analysing your drive - this takes a minute or two..."))
        rootp = du_state["root"]
        threading.Thread(target=lambda: events.put(
            ("du_done", measure_tree(rootp, lambda m: events.put(("status", m))))), daemon=True).start()

    # ---- Space history window: free space day by day, and what grew or shrank since an earlier day.
    # (A window, not a 10th tab: ten tab names don't fit in longer languages.)
    history = {"win": None}

    def open_space_history():
        if history["win"] is not None and history["win"].winfo_exists():
            history["win"].deiconify()
            history["win"].lift()
            history["win"].focus_force()
            return
        win = tk.Toplevel(root)
        history["win"] = win
        win.title(_("Space history"))
        win.geometry("960x680")
        win.minsize(720, 520)
        try:
            win.iconbitmap(resource("spx.ico"))
        except tk.TclError:
            pass
        frm = ttk.Frame(win, padding=18)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, style="Big.TLabel",
                  text=_("Free space on drive {drive}, day by day").format(drive=SYSDRIVE[:2])).pack(anchor="w")
        canvas_bg = LIGHT_CANVAS if theme == "light" else DARK_CANVAS
        chart = tk.Canvas(frm, height=170, highlightthickness=0, bg=canvas_bg)
        chart.pack(fill="x", pady=(8, 6))
        summary_h = ttk.Label(frm, style="Muted.TLabel", text="")
        summary_h.pack(anchor="w")
        row = ttk.Frame(frm)
        row.pack(fill="x", pady=(14, 6))
        ttk.Label(row, text=_("Compare with:")).pack(side="left")
        compare_var = tk.StringVar()
        compare_box = ttk.Combobox(row, textvariable=compare_var, state="readonly", width=34)
        compare_box.pack(side="left", padx=8)
        check_btn = ttk.Button(row, text=_("Check my drive now"))
        check_btn.pack(side="right")
        tree_frame = ttk.Frame(frm)
        tree_frame.pack(fill="both", expand=True)
        tv = ttk.Treeview(tree_frame, columns=("change", "folder", "now"), show="headings", height=10)
        for col, title, w, anchor, stretch in (("change", _("Change"), 110, "e", False),
                                               ("folder", _("Folder"), 560, "w", True),
                                               ("now", _("Size now"), 110, "e", False)):
            tv.heading(col, text=title)
            tv.column(col, width=max(w, tkfont.nametofont("TkHeadingFont").measure(title) + 18), anchor=anchor,
                      stretch=stretch)
        sb = ttk.Scrollbar(tree_frame, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        tv.tag_configure("grew", foreground=lc("#ff6b6b"))
        tv.tag_configure("shrank", foreground=lc("#51cf66"))
        # buttons and hint are packed from the bottom up, so a long list can never push them out of the window
        bottom_h = ttk.Frame(frm)
        bottom_h.pack(fill="x", pady=(10, 0), side="bottom", before=tree_frame)
        info_h = ttk.Label(frm, style="Muted.TLabel", text="", justify="left")
        info_h.pack(fill="x", pady=(8, 0), side="bottom", before=tree_frame)
        # shown only while a scan runs, so an empty list never looks like "nothing happened"
        bar_h = ttk.Progressbar(frm, mode="indeterminate")
        info_h.bind("<Configure>", lambda e: info_h.configure(wraplength=max(200, e.width)))
        open_h = ttk.Button(bottom_h, text=_("Show in Explorer"))
        open_h.pack(side="left")
        ttk.Button(bottom_h, text=_("Close"), command=win.destroy).pack(side="right")
        RECENT = _("New files from the last 7 days (not Windows' own)")
        PRIVACY = _("Double-click a folder to open it. SPX notes your drive once a day when you open it "
                    "(and when auto-clean runs). Saved only on this PC.")
        state = {"choices": {}, "busy": False}

        def short(d):
            return datetime.date.fromisoformat(d).strftime("%d.%m")

        def draw_chart(event=None):
            chart.delete("all")
            days = space_days()[-30:]
            w, h = chart.winfo_width(), int(chart["height"])
            fg = lc("#c9d1d9")
            if not days or w < 50:
                return
            top = max(d["free"] for d in days) or 1
            slot = w / max(len(days), 7)
            for i, d in enumerate(days):
                bh = max(2, (h - 42) * d["free"] / top)
                x0 = i * slot + slot * 0.18
                x1 = (i + 1) * slot - slot * 0.18
                chart.create_rectangle(x0, h - 20 - bh, x1, h - 20, width=0,
                                       fill=lc("#4dabf7") if i < len(days) - 1 else lc("#51cf66"))
                if len(days) <= 10 or i % max(1, len(days) // 8) == 0 or i == len(days) - 1:
                    chart.create_text((x0 + x1) / 2, h - 10, text=short(d["date"]), fill=fg, font=("Segoe UI", 8))
                    chart.create_text((x0 + x1) / 2, h - 26 - bh, text=human(d["free"]), fill=fg,
                                      font=("Segoe UI", 8))
        chart.bind("<Configure>", draw_chart)

        def fill(rows, now_sizes=None):
            state["shown"] = (rows, now_sizes)          # so a scan that clears the list can put it back
            tv.delete(*tv.get_children())
            for p, d in rows[:300]:
                now = (now_sizes or {}).get(p)
                tv.insert("", "end", iid=p, tags=("grew" if d > 0 else "shrank",),
                          values=(("+" if d > 0 else "-") + human(abs(d)), p, human(now) if now is not None else ""))
            if not rows:
                tv.insert("", "end", values=("", _("Nothing grew or shrank by more than 50 MB."), ""))

        def run(work, done):
            """work(report) in the background, done(result) back in the window. work may call report(text)
            from its thread to show how far it got; the window shows it with a moving bar while it runs."""
            state["busy"] = True
            state["msg"] = None
            check_btn.config(state="disabled")
            compare_box.config(state="disabled")
            first = _("Checking drive {drive} - this takes a minute...").format(drive=SYSDRIVE[:2])
            info_h.config(text=first)
            tv.delete(*tv.get_children())
            tv.insert("", "end", iid="__scanning__",
                      values=("", "⏳  " + _("Scanning... the list appears here when it's done."), ""))
            bar_h.pack(fill="x", pady=(8, 0), side="bottom", before=tree_frame)
            bar_h.start(12)
            result = {}

            def report(text):
                state["msg"] = text

            def bg():
                try:
                    result["v"] = work(report)
                except Exception as e:
                    result["e"] = e

            t = threading.Thread(target=bg, daemon=True)
            t.start()
            started = time.time()

            def poll():
                if not win.winfo_exists():
                    return
                if t.is_alive():
                    secs = int(time.time() - started)
                    info_h.config(text=(state["msg"] or first) + "   " + _("({secs} s)").format(secs=secs))
                    win.after(300, poll)
                    return
                bar_h.stop()
                bar_h.pack_forget()
                if tv.exists("__scanning__"):
                    tv.delete("__scanning__")
                state["busy"] = False
                check_btn.config(state="normal")
                compare_box.config(state="readonly")
                if "v" in result:
                    done(result["v"])
                else:
                    info_h.config(text=str(result.get("e", "")))
            poll()

        def today_folders():
            today = datetime.date.today().isoformat()
            return next((d.get("folders") for d in space_days() if d["date"] == today and d.get("folders")), None)

        def show_compare(e=None):
            if state["busy"]:
                return
            choice = compare_var.get()
            if choice == RECENT or choice not in state["choices"]:
                def files_checked(report):
                    return recent_changes(7 * 24, lambda n: report(
                        _("Checking drive {drive} - {count:,} files looked at so far...").format(
                            drive=SYSDRIVE[:2], count=n)))
                run(files_checked, lambda rows: (fill(rows), info_h.config(text=PRIVACY)))
                return
            old = state["choices"][choice]
            now = today_folders()
            if now is None:                     # no measurement today yet: take one first
                run(take_snapshot, lambda sizes: (refresh_history(keep=choice), show_compare()))
                return
            fill(compare_folders(old["folders"], now), now)
            info_h.config(text=PRIVACY)
            summary_h.config(text=_("{then} free on {date}  →  {now} free now ({change})").format(
                then=human(old["free"]), date=short(old["date"]), now=human(space_days()[-1]["free"]),
                change=("+" if space_days()[-1]["free"] >= old["free"] else "-")
                + human(abs(space_days()[-1]["free"] - old["free"]))))

        def refresh_history(keep=None):
            record_space()
            days = space_days()
            today = datetime.date.today().isoformat()
            older = [d for d in days if d["date"] != today and d.get("folders")]
            state["choices"] = {datetime.date.fromisoformat(d["date"]).strftime("%d.%m.%Y"): d for d in reversed(older)}
            compare_box.config(values=list(state["choices"]) + [RECENT])
            compare_var.set(keep if keep in state["choices"] else (next(iter(state["choices"]), RECENT)))
            if len(days) >= 2:
                first = days[0]
                summary_h.config(text=_("{then} free on {date}  →  {now} free now ({change})").format(
                    then=human(first["free"]), date=short(first["date"]), now=human(days[-1]["free"]),
                    change=("+" if days[-1]["free"] >= first["free"] else "-")
                    + human(abs(days[-1]["free"] - first["free"]))))
            else:
                summary_h.config(text=_("No history yet - SPX starts noting your drive today. Until then, the list "
                                        "shows the new files from the last 7 days."))
            draw_chart()

        def open_selected(e=None):
            sel = tv.focus()
            if sel and os.path.exists(sel):
                show_in_explorer(sel)

        def check_now():
            if state["busy"]:
                return
            keep = compare_var.get()
            run(take_snapshot,lambda sizes: (refresh_history(keep=keep),
                                              show_compare() if compare_var.get() != RECENT else
                                              (fill(*state["shown"]) if state.get("shown") else None,
                                               info_h.config(text=PRIVACY))))

        compare_box.bind("<<ComboboxSelected>>", show_compare)
        tv.bind("<Double-1>", open_selected)
        open_h.config(command=open_selected)
        check_btn.config(command=check_now)
        refresh_history()
        show_compare()

    home_history_btn.config(command=open_space_history)
    du_history_btn.config(command=open_space_history)

    def du_open(event=None):
        sel = du.focus()
        if sel and os.path.isdir(sel) and du_state["sizes"]:
            du_show(sel)

    def du_up():
        cur = du_state["cur"]
        if cur and inside(cur, du_state["root"]):
            parent = os.path.dirname(cur.rstrip("\\"))
            du_show(parent if inside(parent, du_state["root"]) else du_state["root"])

    def subtract_size(path, size):
        sizes = du_state["sizes"]
        d = os.path.dirname(path)
        while d in sizes:
            sizes[d] -= size
            if d == du_state["root"]:
                break
            d = os.path.dirname(d)

    def selected_du():
        sel = du.focus()
        if not sel:
            return None
        return sel, os.path.isdir(sel), du.item(sel, "values")

    def update_action():
        info = selected_du() if du.winfo_exists() else None
        act_btn.pack_forget()
        if not info:
            detail_title.config(text=_("Select something in the list"))
            return
        path, is_dir, values = info
        kind, why = classify(path, is_dir)
        detail_title.config(text=f"{os.path.basename(path) or path}   ·   {values[0]}   ·   "
                                 f"{KINDS[kind][0]}  -  {KINDS[kind][1]}",
                            foreground=KINDS[kind][2])
        detail_text.config(text=why)
        label = None
        if kind == "oldwin":
            label = _("🧽  Remove old Windows")
            try:
                made = datetime.datetime.fromtimestamp(os.stat(j(SYSDRIVE, "Windows.old")).st_ctime)
                auto = made + datetime.timedelta(days=10)
                detail_text.config(text=_("Created {made:%d %B %Y} by a Windows update. Windows removes it by itself around "
                                          "{auto:%d %B %Y}.  ").format(made=made, auto=auto) + why)
            except OSError:
                pass
        elif kind == "junk":
            label = _("🧹  Delete contents") if is_dir else _("🧹  Delete file")
        elif kind == "recycle":
            label = _("🗑  Empty Recycle Bin")
        elif is_core_folder(path):
            detail_text.config(text=why + _("  Look inside it (double-click) to remove things from it."))
        elif kind in ("user", "unknown", "maybe", "appdata") and not is_protected(path):
            label = _("♻  Send to Recycle Bin")
        elif kind in ("program", "game"):
            label = _("📦  Go to Programs")
        if label:
            act_btn.config(text=label, state="disabled" if busy["on"] else "normal")
            act_btn.pack(side="left", padx=(10, 0), after=open_btn)

    def do_action():
        info = selected_du()
        if not info:
            return
        if is_excluded(info[0] if isinstance(info, tuple) else info):
            messagebox.showinfo("SPX", _("You told SPX never to touch this folder (Auto-clean settings → "
                                       "Folders SPX never touches)."))
            return
        path, is_dir, values = info
        kind, why = classify(path, is_dir)
        if kind == "oldwin" and STORE:
            messagebox.showinfo(_("Remove old Windows"), _(
                "Windows' own storage settings open now. Open Temporary files there and remove the previous Windows "
                "installation.\n\nAfter that you can no longer go back to your previous Windows version."))
            os.startfile("ms-settings:storagesense")
        elif kind == "oldwin":
            set_busy(True, _("Checking the old Windows backup for personal files..."))
            threading.Thread(target=lambda: events.put(("oldwin_info", old_windows_info())), daemon=True).start()
        elif kind in ("program", "game"):
            nb.select(t_prog)
            show_view("prog")
            if not progs_state["loaded"]:
                load_programs()
        elif kind == "recycle":
            if messagebox.askyesno(_("Empty Recycle Bin"), _("Delete everything in the Recycle Bin forever?")):
                rb_size = recycle_bin_info()[0]
                if empty_recycle_bin():
                    add_stats(cleans=1, bytes_freed=rb_size, biggest_clean=rb_size)
                    report("clean", rb_size)
                du_state["sizes"][path] = 0
                du_show(du_state["cur"])
                refresh_disk()
        elif kind == "junk":
            if not messagebox.askyesno(_("Delete junk"), _("Delete the contents of\n{path}\n\n({values})\n{why}\n\nFiles in use or changed in the last 24 "
                                                        "hours are kept.").format(path=path, values=values[0], why=why)):
                return
            set_busy(True, _("Deleting {path}...").format(path=path))

            def work():
                pairs = [(path, f) for f, _, _ in walk_files(path)] if is_dir \
                    else [(os.path.dirname(path), path)]
                with open_log("analyser") as log:
                    freed, deleted, failed = delete_files(pairs, log, min_age=DAY, prune=is_dir,
                                                          progress=lambda m: events.put(("status", m)),
                                                          label=_("Deleting"))
                events.put(("du_deleted", (path, freed, deleted, failed)))
            threading.Thread(target=work, daemon=True).start()
        else:
            if is_protected(path) or is_core_folder(path):
                messagebox.showerror(_("Protected"), _("SPX doesn't remove Windows, program or main user folders."))
                return
            warn = ""
            if kind == "appdata":
                warn = (_("\n\n⚠ This is app data. Only remove it if the app is uninstalled, "
                        "or you may lose its settings, saves or logins."))
            elif kind == "unknown":
                warn = _("\n\n⚠ SPX doesn't know what this is. Make sure you don't need it.")
            elif kind == "maybe":
                warn = _("\n\nClose the app it belongs to first.")
            if not messagebox.askyesno(_("Send to Recycle Bin"),
                                       _("Move this to the Recycle Bin?\n\n{path}\n({values}){warn}\n\nYou can restore it from the "
                                         "Recycle Bin. Space is freed when you empty it.").format(path=path, values=values[0], warn=warn)):
                return
            size = du_state["sizes"].get(path, 0) if is_dir else os.path.getsize(path)
            if send_to_recycle_bin(path, expect_dir=is_dir) and not os.path.exists(path):
                add_stats(recycled_bytes=size)
                subtract_size(path, size)
                du_state["kinds"][kind] = max(du_state["kinds"].get(kind, 0) - size, 0)
                du_state["kinds"]["recycle"] = du_state["kinds"].get("recycle", 0) + size
                du_show(du_state["cur"])
                draw_breakdown()
                status.config(text=_("Moved {path} to the Recycle Bin ({size}). Empty the Recycle Bin to free the space.").format(path=path, size=human(size)))
            else:
                messagebox.showerror("SPX", _("Couldn't move it - some files may be in use."))

    du.bind("<Double-1>", du_open)
    du.bind("<<TreeviewSelect>>", lambda e: update_action())
    du.bind("<BackSpace>", lambda e: du_up())
    up_btn.config(command=du_up)
    du_scan_btn.config(command=du_measure)

    def pick_drive(event=None):
        new = drive_var.get() + "\\"
        if busy["on"]:
            drive_var.set(du_state["root"][:2])
            return
        if norm(new) == norm(du_state["root"]):
            return
        du_state.update(root=os.path.abspath(new), sizes=None, kinds={}, cur=None)
        du_scan_btn.config(text=_("Analyse drive {drive}").format(drive=new[:2]))
        du.delete(*du.get_children())
        draw_breakdown()
        growth_lbl.config(text="")
        summary_lbl.config(text=_("Find out exactly what fills drive {drive} - and what you can safely delete.").format(drive=new[:2]))
        du_path_lbl.config(text=_("Press 'Analyse drive {drive}' to start. Double-click a folder to look inside it.").format(drive=new[:2]))
        update_action()
    drive_box.bind("<<ComboboxSelected>>", pick_drive)
    act_btn.config(command=do_action)
    open_btn.config(command=lambda: show_in_explorer(du.focus() or du_state["cur"] or du_state["root"]))
    du_path_lbl.config(text=_("Press 'Analyse' to start. Double-click a folder to look inside it."))

    # ================= tab 2: junk cleaner
    t1 = ttk.Frame(nb, padding=12)
    nb.add(t1, text=_(" 🧹  Junk cleaner "))
    ttk.Label(t1, style="Big.TLabel", text=_("Caches, temp files and leftovers - safe to remove. "
                                           "Click a row to tick or untick it.")).pack(anchor="w", pady=(0, 10))
    tree = scrolled_tree(t1, [("chk", "", 44, "center", False), ("name", _("Category"), 260, "w", False),
                              ("files", _("Files"), 90, "e", False), ("size", _("Size"), 110, "e", False),
                              ("note", _("Note"), 340, "w", True)])
    tree.configure(selectmode="none")
    tree.tag_configure("off", foreground="#6b7280")
    scanned = {"done": False}

    def row_values(c):
        mark = "☑" if checked[c.key] else "☐"
        if not scanned["done"]:
            return (mark, c.name, "-", "-", c.note)
        return (mark, c.name, f"{len(c.files):,}", human(c.size), c.skipped_reason or c.note)

    def refresh_row(c):
        tree.item(c.key, values=row_values(c),
                  tags=("junk",) if checked[c.key] and not c.skipped_reason else ("off",))

    for c in cats:
        tree.insert("", "end", iid=c.key, values=row_values(c))
        refresh_row(c)

    def toggle(event):
        iid = tree.identify_row(event.y)
        if iid and not busy["on"]:
            checked[iid] = not checked[iid]
            refresh_row(next(c for c in cats if c.key == iid))
            update_total()
    tree.bind("<Button-1>", toggle)

    bottom = ttk.Frame(t1, padding=(0, 12, 0, 0))
    bottom.pack(fill="x")
    total_lbl = ttk.Label(bottom, style="Big.TLabel")
    total_lbl.pack(side="left")
    auto_var = tk.BooleanVar(value=task_exists())
    auto_chk = ttk.Checkbutton(bottom, text=_("Auto-clean every week"), variable=auto_var, style="Switch.TCheckbutton")
    auto_chk.pack(side="left", padx=24)
    clean_btn = ttk.Button(bottom, text=_("🧹  Clean selected"), style="Accent.TButton")
    clean_btn.pack(side="right")
    scan_btn = ttk.Button(bottom, text=_("Scan"))
    scan_btn.pack(side="right", padx=8)
    buttons += [scan_btn, clean_btn]

    def toggle_auto():
        want = auto_var.get()
        ok, msg = set_auto_task(want)
        if not ok:
            auto_var.set(not want)
            messagebox.showerror("SPX", _("Could not change the weekly clean:\n{msg}").format(msg=msg))
            return
        if want:
            messagebox.showinfo(_("Weekly auto-clean on"),
                                _("Once a week SPX will quietly clean temp files, crash dumps, "
                                "shader caches and the caches of closed apps.\n\n"
                                "It never empties the Recycle Bin and never touches your own files."))
        status.config(text=_("Weekly auto-clean is ON") if want else _("Weekly auto-clean is OFF"))
    auto_chk.config(command=toggle_auto)

    def auto_settings_window():
        win = tk.Toplevel(root)
        win.title(_("Auto-clean settings"))
        win.transient(root)
        win.resizable(False, False)
        frm = ttk.Frame(win, padding=18)
        frm.pack(fill="both", expand=True)
        cfg = auto_settings()
        ttk.Label(frm, text=_("When SPX may clean by itself"), style="Big.TLabel").pack(anchor="w")
        vs = {}
        for key, text in (("auto_ac_only", _("Only when the PC is plugged in (not on battery)")),
                          ("auto_idle_only", _("Only when I haven't used the PC for 10 minutes")),
                          ("auto_notify", _("Show a small notification when it's done"))):
            vs[key] = tk.BooleanVar(value=bool(cfg[key]))
            ttk.Checkbutton(frm, text=text, variable=vs[key]).pack(anchor="w", pady=(6, 0))
        low_row = ttk.Frame(frm)
        low_row.pack(anchor="w", pady=(6, 0))
        vs["auto_low_space"] = tk.BooleanVar(value=bool(cfg["auto_low_space"]))
        ttk.Checkbutton(low_row, text=_("Also clean when drive {drive} has less than").format(drive=SYSDRIVE[:2]),
                        variable=vs["auto_low_space"]).pack(side="left")
        gb_var = tk.IntVar(value=int(cfg["auto_low_gb"]))
        ttk.Spinbox(low_row, from_=2, to=500, textvariable=gb_var, width=5).pack(side="left", padx=6)
        ttk.Label(low_row, text=_("GB free (at most once a day)")).pack(side="left")
        ttk.Label(frm, style="Muted.TLabel", wraplength=520, justify="left",
                  text=_("Auto-clean only removes safe junk: temp files, crash dumps, shader caches and the caches of "
                       "closed apps. It never empties the Recycle Bin and never touches your own files.")
                  ).pack(anchor="w", pady=(8, 14))

        ttk.Label(frm, text=_("Folders SPX never touches"), style="Big.TLabel").pack(anchor="w")
        ttk.Label(frm, style="Muted.TLabel", wraplength=520, justify="left",
                  text=_("Nothing inside these folders is cleaned, recycled or offered for deletion - "
                       "not by auto-clean and not anywhere else in SPX.")).pack(anchor="w")
        ex_list = tk.Listbox(frm, height=4, width=70, activestyle="none")
        ex_list.pack(anchor="w", pady=(6, 4))
        for e in get_settings().get("exclusions", []):
            ex_list.insert("end", e)
        ex_btns = ttk.Frame(frm)
        ex_btns.pack(anchor="w")

        def add_ex():
            d = filedialog.askdirectory(parent=win, title=_("Folder SPX must never touch"))
            if d and os.path.normpath(d) not in ex_list.get(0, "end"):
                ex_list.insert("end", os.path.normpath(d))

        def remove_ex():
            for i in reversed(ex_list.curselection()):
                ex_list.delete(i)
        ttk.Button(ex_btns, text=_("Add folder..."), command=add_ex).pack(side="left")
        ttk.Button(ex_btns, text=_("Remove"), command=remove_ex).pack(side="left", padx=8)

        ttk.Label(frm, text=_("Recent auto-cleans"), style="Big.TLabel").pack(anchor="w", pady=(14, 0))
        hist = get_settings().get("auto_history", [])
        def result_text(r):          # stored in English, shown in the chosen language
            if r.startswith("Low space on "):
                return _("Low space on {drive}").format(drive=r[len("Low space on "):])
            return _(r)
        lines = [_("{when:%d %b %Y %H:%M}").format(when=datetime.datetime.fromtimestamp(h['time'])) + "   "
                 + (_("{result}: freed {freed} ({files:,} files)").format(
                     result=result_text(h['result']), freed=human(h['freed']), files=h['files']) if h.get("freed") or
                    h["result"] in ("Weekly clean",) or h["result"].startswith("Low space") else result_text(h["result"]))
                 for h in hist]
        ttk.Label(frm, style="Muted.TLabel", justify="left",
                  text="\n".join(lines) if lines else (_("No auto-cleans yet.") if task_exists() else
                                                      _("Auto-clean is off. Turn it on with the switch."))
                  ).pack(anchor="w", pady=(4, 14))

        def save():
            with _file_lock:
                s = load_json(SETTINGS_FILE)
                for k, v in vs.items():
                    s[k] = bool(v.get())
                try:
                    s["auto_low_gb"] = max(2, int(gb_var.get()))
                except (tk.TclError, ValueError):
                    pass
                s["exclusions"] = list(ex_list.get(0, "end"))
                saved = save_json(SETTINGS_FILE, s)
            if not saved:                     # keep the window open, so nothing the user typed is lost
                messagebox.showwarning("SPX", _("Couldn't save - the settings file is in use. Please try again in a moment."),
                                       parent=win)
                return
            load_exclusions()
            status.config(text=_("Auto-clean settings saved."))
            win.destroy()
        bb = ttk.Frame(frm)
        bb.pack(fill="x")
        ttk.Button(bb, text=_("Save"), style="Accent.TButton", command=save).pack(side="right")
        ttk.Button(bb, text=_("Cancel"), command=win.destroy).pack(side="right", padx=8)
        win.bind("<Escape>", lambda e: win.destroy())
        win.grab_set()

    ttk.Button(bottom, text="⚙", width=3, command=auto_settings_window).pack(side="left", padx=(0, 8))
    last_auto_lbl = ttk.Label(bottom, style="Muted.TLabel", text="")
    last_auto_lbl.pack(side="left")
    portable = FROZEN and not STORE and norm(sys.executable) != norm(INSTALLED_EXE)
    if portable and not task_exists():
        # running without installing: nothing may keep running in the background or point at this file
        auto_chk.config(state="disabled")
        last_auto_lbl.config(text=_("Install SPX to use auto-clean"))
    _h = get_settings().get("auto_history", [])
    if _h and task_exists():
        _d = (time.time() - _h[0]["time"]) / DAY
        _when = _("today") if _d < 1 else _("yesterday") if _d < 2 else _("{n} days ago").format(n=int(round(_d)))
        last_auto_lbl.config(text=_("Last: {when}, freed {freed}").format(when=_when, freed=human(_h[0]['freed']))
                             if _h[0].get("freed") else _("Last: {when}").format(when=_when))

    def selected_cats():
        return [c for c in cats if checked[c.key] and not c.skipped_reason and c.files]

    def update_total():
        if scanned["done"]:
            total_lbl.config(text=_("Selected:  {sum}").format(sum=human(sum(c.size for c in selected_cats()))))
        else:
            total_lbl.config(text=_("Press Scan to find junk."))
        clean_btn.config(state="normal" if scanned["done"] and not busy["on"] else "disabled")

    def do_scan():
        set_busy(True, _("Scanning..."))

        def work():
            procs = running_processes()
            for c in cats:
                events.put(("status", _("Scanning {name}...").format(name=c.name)))
                scan_category(c, admin, procs)
                events.put(("row", c))
            events.put(("scan_done", None))
        threading.Thread(target=work, daemon=True).start()

    def do_clean():
        todo = selected_cats()
        if not todo:
            messagebox.showinfo("SPX", _("Nothing selected to clean."))
            return
        lines = "\n".join(f"  • {c.name}: {human(c.size)}" for c in todo)
        extra = _("\n\nThe Recycle Bin will be emptied forever.") if any(c.key == "recycle" for c in todo) else ""
        if any(c.key == "bcookies" for c in todo):
            extra += _("\n\nCookies: you will be signed out of every website (email, shops, social media...).")
        if any(c.key == "bhistory" for c in todo):
            extra += _("\n\nHistory: the list of sites you visited is cleared. Bookmarks and passwords stay.")
        if not messagebox.askyesno(_("Confirm cleaning"),
                                   _("These files will be deleted:\n\n{lines}{extra}\n\nContinue?").format(lines=lines, extra=extra)):
            return
        set_busy(True, _("Cleaning..."))

        def work():
            freed = deleted = failed = 0
            with open_log() as log:
                for c in todo:
                    f, d, x = clean_category(c, log, lambda m: events.put(("status", m)))
                    freed, deleted, failed = freed + f, deleted + d, failed + x
                logname = log.name
            events.put(("clean_done", (freed, deleted, failed, logname)))
        threading.Thread(target=work, daemon=True).start()

    scan_btn.config(command=do_scan)
    clean_btn.config(command=do_clean)

    # ================= tab: RAM cleaner
    t_ram = ttk.Frame(nb, padding=12)
    nb.add(t_ram, text=_(" 🧠  RAM cleaner "))
    ram_card = ttk.Frame(t_ram, style="Card.TFrame", padding=(18, 14))
    ram_card.pack(fill="x")
    ram_card.columnconfigure(0, weight=1)
    ram_lbl = ttk.Label(ram_card, font=("Segoe UI Semibold", 18))
    ram_lbl.grid(row=0, column=0, sticky="w")
    ram_free_btn = ttk.Button(ram_card, text=_("🧠  Free up RAM"), style="Accent.TButton")
    ram_free_btn.grid(row=0, column=1, sticky="e")
    ram_bar = ttk.Progressbar(ram_card, maximum=100)
    ram_bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(12, 6))
    ram_sub = ttk.Label(ram_card, style="Muted.TLabel")
    ram_sub.grid(row=2, column=0, columnspan=2, sticky="w")
    ttk.Label(ram_card, style="Muted.TLabel", wraplength=1040, justify="left", text=(
        _("ℹ️  What is RAM?  It's your PC's short-term memory. Open programs keep what they're working on in RAM "
        "because it's much faster than your drive. When it's full, Windows has to use the slower drive instead "
        "and your PC feels laggy. Freeing RAM never deletes your files."))).grid(row=3, column=0, columnspan=2, sticky="w", pady=(10, 0))
    ttk.Label(t_ram, style="Hint.TLabel", wraplength=1080, justify="left", text=(
        (_("Free up RAM asks every program to give back memory it isn't using right now, and clears the memory "
           "cache Windows keeps.") if admin else
         _("Free up RAM asks every program to give back memory it isn't using right now.") if STORE else
         _("Free up RAM asks every program to give back memory it isn't using right now. In Deep clean mode it "
           "also clears the memory cache Windows keeps."))
        + " " + _("Best right before a game or a heavy app. RAM slowly fills up again as you use your PC - "
                  "that's normal."))).pack(anchor="w", pady=(10, 10))
    ttk.Label(t_ram, style="Big.TLabel", text=_("What's using your RAM")).pack(anchor="w", pady=(0, 8))
    ram_tree = scrolled_tree(t_ram, [("name", _("Program"), 260, "w", False), ("count", _("Processes"), 100, "e", False),
                                     ("ram", _("RAM"), 110, "e", False), ("note", _("Note"), 400, "w", True)])
    ram_bottom = ttk.Frame(t_ram, padding=(0, 12, 0, 0))
    ram_bottom.pack(fill="x")
    ttk.Label(ram_bottom, style="Muted.TLabel",
              text=_("Click a program, then Close program. SPX never closes parts of Windows.")).pack(side="left")
    ram_close_btn = ttk.Button(ram_bottom, text=_("Close program"))
    ram_close_btn.pack(side="right")
    ram_reload_btn = ttk.Button(ram_bottom, text=_("Refresh"))
    ram_reload_btn.pack(side="right", padx=8)
    buttons += [ram_free_btn, ram_close_btn, ram_reload_btn]
    ram_rows = {}

    def refresh_ram_meter():
        s = ram_status()
        pct = s["used"] / s["total"] * 100 if s["total"] else 0
        ram_lbl.config(text=_("RAM in use:  {used} of {total}   ({pct:.0f}%)").format(used=human(s['used']), total=human(s['total']), pct=pct))
        ram_bar["value"] = pct
        ram_sub.config(text=_("Available: {avail}").format(avail=human(s['avail']))
                            + (_("     ·     Cached by Windows: {cached}").format(cached=human(s['cached'])) if s["cached"] else ""))

    def ram_tick():
        try:
            if nb.select() == str(t_ram) and not busy["on"]:
                refresh_ram_meter()
        except Exception:
            pass
        root.after(2000, ram_tick)

    def load_ram_list():
        threading.Thread(target=lambda: events.put(("ram_list", ram_processes())), daemon=True).start()

    def fill_ram(groups):
        ram_tree.delete(*ram_tree.get_children())
        ram_rows.clear()
        for i, g in enumerate(groups[:80]):
            iid = f"ram{i}"
            ram_rows[iid] = g
            ram_tree.insert("", "end", iid=iid, values=(g["name"], g["count"], human(g["ram"]), g["note"]),
                            tags=(g["kind"],))

    def do_quick_clean():
        if not messagebox.askyesno(_("Clean my PC"),
                                   _("Clean my PC in one click?\n\n"
                                   "• Deletes safe junk: temp files, browser and app caches, crash reports and "
                                   "update leftovers (files in use are skipped)\n"
                                   "• Frees up RAM\n\n"
                                   "Your own files and the Recycle Bin are not touched. Programs that are open "
                                   "(like your browser or Steam) are skipped - close them first to clean their "
                                   "caches too.")):
            return
        set_busy(True, _("Cleaning junk and freeing RAM..."))
        threading.Thread(target=lambda: events.put(("quick_done", quick_clean(admin))), daemon=True).start()

    quick_btn.config(command=do_quick_clean)
    buttons.append(quick_btn)

    def do_free_ram():
        set_busy(True, _("Freeing up RAM..."))
        threading.Thread(target=lambda: events.put(("ram_done", free_ram(admin))), daemon=True).start()

    def do_close_program():
        sel = ram_tree.selection()
        if not sel:
            messagebox.showinfo("SPX", _("Click a program in the list first."))
            return
        g = ram_rows[sel[0]]
        if g["kind"] in ("system", "self"):
            messagebox.showinfo("SPX", _("{name} is part of Windows and keeps your PC running, so SPX won't close it.").format(name=g['name']) if g["kind"] == "system" else _("That's SPX itself."))
            return
        if not messagebox.askyesno(_("Close program"), _("Close {name}?\n\nIt uses {ram} of RAM. Save your work in it first.").format(name=g['name'], ram=human(g['ram']))):
            return
        if not close_program(g["exe"]):
            if messagebox.askyesno(_("Force close"), _("{name} didn't close by itself (it may be running in the background).\n\nForce it to "
                                                    "close? Anything unsaved in it will be lost.").format(name=g['name'])):
                close_program(g["exe"], force=True)
        status.config(text=_("Closed {name}.").format(name=g['name']))
        root.after(1500, lambda: (refresh_ram_meter(), load_ram_list()))

    ram_free_btn.config(command=do_free_ram)
    ram_close_btn.config(command=do_close_program)
    ram_reload_btn.config(command=lambda: (refresh_ram_meter(), load_ram_list()))
    refresh_ram_meter()
    root.after(2000, ram_tick)

    # ================= startup programs
    t_start = ttk.Frame(nb, padding=12)
    nb.add(t_start, text=_(" 🚀  Startup "))
    st_head = ttk.Label(t_start, style="Big.TLabel", text=_("Programs that start with Windows"))
    st_head.pack(anchor="w")
    ttk.Label(t_start, style="Hint.TLabel", wraplength=1080, justify="left", text=(
        _("Every program here opens by itself when your PC starts, which makes startup slower and uses RAM. "
        "Turning one off doesn't uninstall it - you can still open it yourself, and turn it back on here "
        "or in Task Manager anytime."))).pack(anchor="w", pady=(4, 10))
    st_tree = scrolled_tree(t_start, [("name", _("Program"), 250, "w", False), ("state", _("Starts with Windows"), 150, "w", False),
                                      ("where", _("For"), 90, "w", False), ("note", _("Note"), 450, "w", True)])
    st_tree.tag_configure("st_on", foreground="#f6c177")
    st_tree.tag_configure("st_off", foreground="#6b7280")
    st_tree.tag_configure("st_keep", foreground="#4ade80")
    st_bottom = ttk.Frame(t_start, padding=(0, 12, 0, 0))
    st_bottom.pack(fill="x")
    st_hint = ttk.Label(st_bottom, style="Muted.TLabel", text=_("Click a program, then Turn off or Turn on."))
    st_hint.pack(side="left")
    st_on_btn = ttk.Button(st_bottom, text=_("Turn on"))
    st_on_btn.pack(side="right")
    st_off_btn = ttk.Button(st_bottom, text=_("Turn off"), style="Accent.TButton")
    st_off_btn.pack(side="right", padx=8)
    st_rows, st_state = {}, {"stale": False}

    def load_startup():
        st_state["stale"] = False
        st_tree.delete(*st_tree.get_children())
        st_rows.clear()
        items = startup_items()
        for i, it in enumerate(items):
            iid = f"st{i}"
            st_rows[iid] = it
            tag = "st_keep" if it["keep"] else ("st_on" if it["enabled"] else "st_off")
            st_tree.insert("", "end", iid=iid, tags=(tag,), values=(
                it["name"], _("Yes") if it["enabled"] else _("No (turned off)"),
                {"you": _("you"), "all users": _("all users")}.get(it["where"], it["where"]), it["note"]))
        on = sum(1 for it in items if it["enabled"])
        st_head.config(text=_("Programs that start with Windows  ·  {on} on, {count} off").format(on=on, count=len(items) - on))

    def toggle_startup(on):
        sel = st_tree.selection()
        if not sel:
            messagebox.showinfo("SPX", _("Click a program in the list first."))
            return
        it = st_rows[sel[0]]
        if it["enabled"] == on:
            status.config(text=(_("{name} is already on.") if on else _("{name} is already off.")).format(name=it['name']))
            return
        if not on and it["keep"] and not messagebox.askyesno(
                _("Turn off"), _("{name}: {note}.\n\nTurn it off anyway?").format(name=it['name'], note=it['note'])):
            return
        if STORE:           # a Store app can't change this switch itself: Windows' own page can
            messagebox.showinfo("SPX", _("Windows' own Startup settings open now. Turn {name} on or off there.")
                                .format(name=it["name"]))
            os.startfile("ms-settings:startupapps")
            # show the new state when the user is back in SPX (a moment later: closing this message also gives focus)
            root.after(1500, lambda: st_state.update(stale=True))
            return
        try:
            set_startup(it, on)
        except PermissionError:
            messagebox.showinfo("SPX", _("{name} starts for all users, so changing it needs Deep clean mode (the button at the "
                                         "top).").format(name=it['name']))
            return
        except OSError as e:
            messagebox.showerror("SPX", _("Couldn't change {name}: {e}").format(name=it['name'], e=e))
            return
        status.config(text=(_("{name} will now start with Windows.") if on else
                            _("{name} will no longer start with Windows.")).format(name=it['name']))
        load_startup()

    st_off_btn.config(command=lambda: toggle_startup(False))
    st_on_btn.config(command=lambda: toggle_startup(True))
    nb.bind("<<NotebookTabChanged>>", lambda e: load_startup() if nb.select() == str(t_start) else None, add="+")
    if STORE:
        root.bind("<FocusIn>", lambda e: load_startup() if st_state["stale"] and e.widget is root else None, add="+")

    # ================= tab 3: programs
    t_prog = ttk.Frame(nb, padding=12)
    nb.add(t_prog, text=_(" 📦  Programs "))
    # two views: the installed programs (uninstall) and App updates (winget). The Store build has only the first.
    prog_switch = ttk.Frame(t_prog)
    if not STORE:
        prog_switch.pack(fill="x", pady=(0, 10))
    prog_page = ttk.Frame(t_prog)
    prog_page.pack(fill="both", expand=True)
    upd_page = ttk.Frame(t_prog)
    ptop = ttk.Frame(prog_page)
    ptop.pack(fill="x", pady=(0, 8))
    prog_summary = ttk.Label(ptop, style="Big.TLabel", text=_("SPX checks every program: is it safe to uninstall?"))
    prog_summary.pack(side="left")
    prog_search = tk.StringVar()
    prog_search_entry = ttk.Entry(ptop, textvariable=prog_search, width=20)
    prog_search_entry.pack(side="right")
    ttk.Label(ptop, text=_("Search "), style="Muted.TLabel").pack(side="right")
    prog_filter = tk.StringVar(value=_("All programs"))
    ttk.Combobox(ptop, textvariable=prog_filter, state="readonly", width=20,
                 values=[_("All programs"), _("Safe to uninstall"), _("Careful"), _("Keep")]).pack(side="right", padx=14)
    plegend = ttk.Frame(prog_page)
    plegend.pack(fill="x", pady=(0, 8))
    for v, text in (("safe", _("Safe to uninstall - a normal app")), ("careful", _("Careful - read why first")),
                    ("keep", _("Keep - your PC or other programs need it"))):
        ttk.Label(plegend, text="■", foreground=PROG_VERDICTS[v][1], font=("Segoe UI", 12)).pack(side="left")
        ttk.Label(plegend, text=text).pack(side="left", padx=(3, 20))

    prog = scrolled_tree(prog_page, [("name", _("Program"), 330, "w", True),
                                  ("verdict", _("Can I uninstall it?"), 160, "w", False),
                                  ("size", _("Size"), 90, "e", False), ("used", _("Last opened"), 110, "center", False),
                                  ("date", _("Installed"), 100, "center", False)])
    for v, (_x, colour) in PROG_VERDICTS.items():
        prog.tag_configure("p_" + v, foreground=colour)
    prog.tag_configure("p_gone", foreground="#868e96")

    pdetail = ttk.Frame(prog_page, style="Card.TFrame", padding=(14, 10))
    pdetail.pack(fill="x", pady=(10, 0), side="bottom", before=prog.master)
    pbtns = ttk.Frame(pdetail)
    pbtns.pack(side="right", padx=(12, 0))
    pleft = ttk.Frame(pdetail)
    pleft.pack(side="left", fill="x", expand=True)
    ptitle = ttk.Label(pleft, style="Big.TLabel", text=_("Select a program"))
    ptitle.pack(anchor="w")
    ptext = ttk.Label(pleft, style="Hint.TLabel", wraplength=640, justify="left",
                      text=_("SPX tells you if it's safe to uninstall and why. Microsoft Store apps are listed too. "
                           "Tip: hold Ctrl to select several programs."))
    ptext.pack(anchor="w", pady=(4, 0))
    reload_btn = ttk.Button(pbtns, text=_("Refresh"))
    reload_btn.pack(side="left")
    ttk.Button(pbtns, text=_("Windows Apps"),
               command=lambda: os.startfile("ms-settings:appsfeatures")).pack(side="left", padx=8)
    unins_btn = ttk.Button(pbtns, text=_("🗑  Uninstall"), style="Accent.TButton", state="disabled")
    unins_btn.pack(side="left")
    buttons.append(reload_btn)
    progs_state = {"list": [], "loaded": False, "pending": None}
    upd_state = {"list": [], "ticked": set(), "results": {}, "checked": False, "shown": False}
    sig_cache = {}       # uninstall command -> (signer, verified) or None while checking
    FILTERS = {_("Safe to uninstall"): "safe", _("Careful"): "careful", _("Keep"): "keep"}

    def fill_programs():
        sel = prog.focus()
        prog.delete(*prog.get_children())
        q = prog_search.get().lower().strip()
        want = FILTERS.get(prog_filter.get())
        safe_total = safe_count = 0
        for i, p in enumerate(progs_state["list"]):
            v = p["_verdict"]
            if v == "safe":
                safe_total += p["size"]
                safe_count += 1
            if want and v != want:
                continue
            if q and q not in p["name"].lower() and q not in p["publisher"].lower():
                continue
            prog.insert("", "end", iid=str(i), tags=("p_gone" if p.get("_broken") else "p_" + v,),
                        values=(p["name"], _("Already removed?") if p.get("_broken") else PROG_VERDICTS[v][0],
                                human(p["size"]) if p["size"] else "?",
                                when_text(p["_last"]), p["date"]))
        prog_summary.config(text=_("{count} programs  ·  {safe_count} safe to uninstall ({safe_total})").format(count=len(progs_state['list']), safe_count=safe_count, safe_total=human(safe_total)))
        if sel and prog.exists(sel):
            prog.focus(sel)
            prog.selection_set(sel)
        update_prog_detail()

    def update_prog_detail():
        many = [progs_state["list"][int(i)] for i in prog.selection() if prog.exists(i)]
        if len(many) > 1:
            ok = [p for p in many if p["_verdict"] not in ("keep", "self") and not p.get("_broken")]
            size = sum(p["size"] for p in ok)
            ptitle.config(text=_("{count} programs selected   ·   {size}").format(count=len(many), size=human(size)), foreground="")
            n_care = sum(p["_verdict"] == "careful" for p in ok)
            ptext.config(text=_("SPX will open their uninstallers one after another. ").format()
                              + (_("{n_care} of them are marked Careful - you'll see why before anything starts. ").format(n_care=n_care)
                                 if n_care else "")
                              + (_("{count} marked Keep will be skipped.").format(count=len(many) - len(ok)) if len(ok) < len(many) else ""))
            unins_btn.config(text=_("🗑  Uninstall {count} programs").format(count=len(ok)) if len(ok) > 1 else _("🗑  Uninstall"),
                             state="disabled" if busy["on"] or not ok else "normal")
            return
        unins_btn.config(text=_("🗑  Uninstall"))
        sel = prog.focus()
        if not sel or not prog.exists(sel):
            ptitle.config(text=_("Select a program"), foreground="")
            unins_btn.config(state="disabled")
            return
        p = progs_state["list"][int(sel)]
        v = p["_verdict"]
        ptitle.config(text=f"{p['name']}   ·   {human(p['size']) if p['size'] else _('size unknown')}   ·   "
                           f"{PROG_VERDICTS[v][0]}", foreground=PROG_VERDICTS[v][1])
        text = p["_why"]
        loc = p["location"].strip().strip('"')
        if loc[1:2] == ":" and loc[:2].upper() != SYSDRIVE[:2].upper():
            text += _("  Note: it's on drive {drive}, so uninstalling it won't free space on {drive2}.").format(drive=loc[:2].upper(), drive2=SYSDRIVE[:2])
        if p["_last"]:
            text += _("  Last opened: {when} (from Windows' records).").format(when=when_text(p['_last']).lower())
        if v == "keep":
            text += _("  SPX won't uninstall it. (If you really must, use Windows Apps.)")
        facts = [_("Publisher: {publisher}").format(publisher=p['publisher'] or _("not given"))]
        if p["size"]:
            facts.append(_("Size measured by SPX") if p.get("measured") else _("Size as reported by the program"))
        if p["version"]:
            facts.append(_("Version {version}").format(version=p['version']))
        if p.get("appx"):
            facts.append(_("Microsoft Store app"))
        sig = sig_cache.get(p["uninstall"])
        if sig:
            facts.append(_("Uninstaller signed by {sig} ✔").format(sig=sig[0]) if sig[1] else
                         _("Uninstaller signature not valid") if sig[1] is False and sig[0] else _("Uninstaller not signed"))
        elif not p.get("appx") and uninstaller_exe(p["uninstall"]) and p["uninstall"] not in sig_cache:
            sig_cache[p["uninstall"]] = None
            threading.Thread(target=lambda u=p["uninstall"]: events.put(
                ("sig", (u, signature_info(uninstaller_exe(u))))), daemon=True).start()
        if p.get("_broken"):
            ptitle.config(text=_("{name}   ·   Already removed?").format(name=p['name']), foreground="#868e96")
            text = (_("Its uninstaller and its folder are gone - it was probably deleted by hand, so only its entry in "
                    "Windows' list of programs is left. SPX can remove that leftover entry (a backup is saved first)."))
            unins_btn.config(text=_("🧹  Remove leftover entry"))
        ptext.config(text=text + "\n" + "   ·   ".join(facts))
        unins_btn.config(state="disabled" if busy["on"] or (v in ("keep", "self") and not p.get("_broken"))
                         else "normal")
    busy_hooks.append(update_prog_detail)

    prog.bind("<<TreeviewSelect>>", lambda e: update_prog_detail())
    prog_search.trace_add("write", lambda *a: fill_programs())
    prog_filter.trace_add("write", lambda *a: fill_programs())

    def load_programs():
        progs_state["loaded"] = True
        set_busy(True, _("Checking installed programs..."))

        def work():
            progs = installed_programs()
            have = {p["name"].lower() for p in progs}
            progs += [a for a in store_apps() if a["name"].lower() not in have]
            used = last_used_map()
            for p in progs:
                p["_verdict"], p["_why"] = classify_program(p)
                p["_broken"] = not STORE and is_leftover_entry(p)
                p["_last"] = max((used.get(e, 0) for e in program_exes(p)), default=0)
            events.put(("progs", progs))
            # measure programs that don't report their size
            for p in progs:
                loc = p["location"].strip('"')
                shared = {norm(x).rstrip("\\") for x in (PROGFILES, PROGFILES86, SYSDRIVE, LOCAL, ROAMING, HOME,
                                                          PROGRAMDATA, WINDIR, j(LOCAL, "Programs"))}
                if not p["size"] and loc and os.path.isdir(loc) and norm(loc).rstrip("\\") not in shared:
                    p["size"] = sum(s for _, s, _ in walk_files(loc))
                    p["measured"] = True
            progs.sort(key=lambda x: -x["size"])
            events.put(("progs_done", progs))
        threading.Thread(target=work, daemon=True).start()

    def do_uninstall_many(chosen):
        todo = [p for p in chosen if p["_verdict"] not in ("keep", "self") and not p.get("_broken")]
        if not todo:
            return
        if len(todo) == 1:
            prog.selection_set(str(progs_state["list"].index(todo[0])))
            prog.focus(str(progs_state["list"].index(todo[0])))
            return do_uninstall()
        careful = [p for p in todo if p["_verdict"] == "careful"]
        if careful and not messagebox.askyesno(
                _("Careful"), _("Some of these are marked Careful:\n\n")
                + "\n\n".join(f"⚠ {p['name']}\n{p['_why']}" for p in careful[:6])
                + _("\n\nDo you still want to uninstall them?"), icon="warning"):
            return
        total = sum(p["size"] for p in todo)
        if not messagebox.askyesno(
                _("Uninstall programs"), _("Uninstall these {count} programs ({total})?\n\n").format(count=len(todo), total=human(total))
                + "\n".join(f"  • {p['name']}" for p in todo[:15]) + ("\n  ..." if len(todo) > 15 else "")
                + _("\n\nTheir uninstallers will open one at a time - follow the steps in each. If one asks whether "
                  "to keep your settings or saves, choose 'keep' if you might use it again.\n\n"
                  "SPX refreshes the list when they're all done.")):
            return
        progs_state["batch"] = todo

        def work():
            if admin:
                events.put(("status", _("Creating a Windows restore point first (can take a minute)...")))
                create_restore_point(_("SPX: before uninstalling {count} programs").format(count=len(todo)))
            failed = []
            for i, p in enumerate(todo, 1):
                events.put(("status", _("Uninstalling {i} of {count}: {name} - follow the steps in its window...").format(i=i, count=len(todo), name=p['name'])))
                if not run_uninstaller(p["uninstall"], wait=True):
                    failed.append(p["name"])
                    continue
                if i < len(todo) and any(q["name"] == p["name"] for q in installed_programs()):
                    answer = queue.Queue()
                    events.put(("batch_ask", (p["name"], todo[i]["name"], answer)))
                    if not answer.get():
                        break
            events.put(("batch_done", failed))
        set_busy(True, _("Uninstalling {count} programs...").format(count=len(todo)))
        threading.Thread(target=work, daemon=True).start()

    def do_uninstall():
        many = [progs_state["list"][int(i)] for i in prog.selection() if prog.exists(i)]
        if len(many) > 1:
            return do_uninstall_many(many)
        sel = prog.focus()
        if not sel:
            return
        p = progs_state["list"][int(sel)]
        v = p["_verdict"]
        if p.get("_broken"):
            if messagebox.askyesno(_("Remove leftover entry"),
                                   _("{name} is still in Windows' list of programs, but its uninstaller and its folder are "
                                     "gone.\n\nRemove the leftover entry from the list?\n\nSPX saves a backup first, so you can "
                                     "put it back with a double-click.").format(name=p['name'])):
                ok, msg = remove_leftover_entry(p)
                (messagebox.showinfo if ok else messagebox.showwarning)(_("Remove leftover entry"), msg)
                if ok:
                    load_programs()
            return
        if v in ("keep", "self"):
            return
        size = human(p["size"]) if p["size"] else _("unknown size")
        if v == "careful" and not messagebox.askyesno(
                _("Careful"), _("{name}\n\n⚠ {why}\n\nDo you still want to uninstall it?").format(name=p['name'], why=p['_why']), icon="warning"):
            return
        if not messagebox.askyesno(
                _("Uninstall"), _("Uninstall {name} ({size})?\n\n").format(name=p['name'], size=size)
                             + (f"✔ {p['_why'] if p.get('appx') else _(SAFE_TEXT)}\n\n" if v == "safe" else "")
                             + (_("Windows will remove it in the background.\n\n") if p.get("appx") else
                                _("Its own uninstaller will open - follow the steps there. If it asks whether to "
                                "keep your settings or saves, choose 'keep' if you might use it again.\n\n"))
                             + _("SPX refreshes the list when it's done.")):
            return
        progs_state["pending"], progs_state["pending_size"], progs_state["pending_prog"] = p["name"], p["size"], p
        def work():
            if admin:
                events.put(("status", _("Creating a Windows restore point first (can take a minute)...")))
                made = create_restore_point(_("SPX: before uninstalling {name}").format(name=p['name']))
                events.put(("status", (_("Restore point created. ") if made else _("No new restore point (Windows allows one a day, or System Restore is off). "))
                            + _("Uninstalling {name} - follow the steps in its window...").format(name=p['name'])))
            events.put(("unins_done", (p["name"], run_uninstaller(p["uninstall"], wait=True))))
        set_busy(True, _("Uninstalling {name} - follow the steps in its window...").format(name=p['name']))
        threading.Thread(target=work, daemon=True).start()

    unins_btn.config(command=do_uninstall)
    reload_btn.config(command=load_programs)
    nb.bind("<<NotebookTabChanged>>",
            lambda e: load_programs() if nb.select() == str(t_prog) and not progs_state["loaded"]
            and not upd_state["shown"] else None, add="+")

    # ---------------- Programs → App updates (winget). SPX never updates anything until "Update selected".
    switch_btns = {}

    def show_view(which):
        upd_state["shown"] = which == "upd_tree"
        (prog_page if which == "upd_tree" else upd_page).pack_forget()
        (upd_page if which == "upd_tree" else prog_page).pack(fill="both", expand=True)
        for k, b in switch_btns.items():
            b.config(style="Accent.TButton" if k == which else "TButton")
        if which == "upd_tree" and not upd_state["checked"]:
            check_app_updates()
        elif which == "prog" and not progs_state["loaded"] and nb.select() == str(t_prog):
            load_programs()

    def open_app_updates():
        nb.select(t_prog)
        show_view("upd_tree")

    switch_btns["prog"] = ttk.Button(prog_switch, text=_("📦  Installed programs"), command=lambda: show_view("prog"))
    switch_btns["prog"].pack(side="left")
    switch_btns["upd_tree"] = ttk.Button(prog_switch, text=_("🔄  App updates"), command=lambda: show_view("upd_tree"))
    switch_btns["upd_tree"].pack(side="left", padx=(8, 0))
    switch_btns["prog"].config(style="Accent.TButton")

    utop = ttk.Frame(upd_page)
    utop.pack(fill="x", pady=(0, 4))
    upd_summary = ttk.Label(utop, style="Big.TLabel", text=_("Which of your apps have a newer version?"))
    upd_summary.pack(side="left")
    upd_show_ignored = tk.BooleanVar(value=False)
    ttk.Checkbutton(utop, text=_("Show ignored apps"), variable=upd_show_ignored,
                    command=lambda: fill_updates()).pack(side="right")
    ttk.Label(upd_page, style="Muted.TLabel", wraplength=900, justify="left", text=_(
        "SPX uses winget, the updater built into Windows: downloads come from the official app catalog and are "
        "checked before they install. Nothing is updated until you press Update.")).pack(anchor="w", pady=(0, 8))
    upd_tree = scrolled_tree(upd_page, [("tick", "", 40, "center", False), ("name", _("App"), 300, "w", True),
                                   ("version", _("You have"), 130, "w", False),
                                   ("available", _("New version"), 130, "w", False),
                                   ("note", _("Note"), 290, "w", False)])
    upd_tree.tag_configure("u_major", foreground=PROG_VERDICTS["careful"][1])
    upd_tree.tag_configure("u_system", foreground="#868e96")
    upd_tree.tag_configure("u_ignored", foreground="#868e96")
    upd_tree.tag_configure("u_done", foreground=PROG_VERDICTS["safe"][1])
    upd_tree.tag_configure("u_failed", foreground=PROG_VERDICTS["keep"][1])

    udetail = ttk.Frame(upd_page, style="Card.TFrame", padding=(14, 10))
    udetail.pack(fill="x", pady=(10, 0), side="bottom", before=upd_tree.master)
    ubtns = ttk.Frame(udetail)
    ubtns.pack(side="right", padx=(12, 0))
    uleft = ttk.Frame(udetail)
    uleft.pack(side="left", fill="x", expand=True)
    utitle = ttk.Label(uleft, style="Big.TLabel", text=_("Tick the apps to update"))
    utitle.pack(anchor="w")
    utext = ttk.Label(uleft, style="Hint.TLabel", wraplength=520, justify="left", text=_(
        "Click the box to tick or untick an app. Major updates and system components start unticked."))
    utext.pack(anchor="w", pady=(4, 0))
    ucheck_btn = ttk.Button(ubtns, text=_("Check for updates"))
    ucheck_btn.pack(side="left")
    uignore_btn = ttk.Button(ubtns, text=_("Ignore this app"), state="disabled")
    uignore_btn.pack(side="left", padx=8)
    uupd_btn = ttk.Button(ubtns, text=_("⬆  Update"), style="Accent.TButton", state="disabled")
    uupd_btn.pack(side="left")
    buttons.append(ucheck_btn)
    UPD_NOTES = {"major": N_("Major update - check before updating"), "system": N_("System component")}

    def ignored_ids():
        return set(get_settings().get("ignored_updates", []))

    def todo_updates():
        ign = ignored_ids()
        return [u for u in upd_state["list"] if u["id"] in upd_state["ticked"] and u["id"] not in ign
                and u["id"] not in upd_state["results"]]

    def fill_updates():
        sel = upd_tree.focus()
        upd_tree.delete(*upd_tree.get_children())
        ign = ignored_ids()
        waiting = 0
        for u in upd_state["list"]:
            done = upd_state["results"].get(u["id"])
            if u["id"] in ign and not upd_show_ignored.get():
                continue
            if done:
                tag, tick = ("u_done", "✔") if done[0] else ("u_failed", "✖")
                note = done[1]
                waiting += not done[0]
            elif u["id"] in ign:
                tag, tick, note = "u_ignored", "", _("Ignored")
            else:
                waiting += 1
                tag = "u_" + u["kind"] if u["kind"] != "ok" else ""
                tick = "☑" if u["id"] in upd_state["ticked"] else "☐"
                note = _(UPD_NOTES[u["kind"]]) if u["kind"] in UPD_NOTES else ""
            upd_tree.insert("", "end", iid=u["id"], tags=(tag,), values=(tick, u["name"], u["version"], u["available"], note))
        if upd_state["checked"]:
            upd_summary.config(text=_("Apps with a newer version: {count}").format(count=waiting) if waiting
                               else _("All your apps are up to date"))
        if sel and upd_tree.exists(sel):
            upd_tree.focus(sel)
            upd_tree.selection_set(sel)
        update_upd_buttons()

    def update_upd_buttons():
        n = len(todo_updates())
        uupd_btn.config(text=_("⬆  Update {count} apps").format(count=n) if n > 1 else _("⬆  Update"),
                        state="normal" if n and not busy["on"] else "disabled")
        sel = upd_tree.focus()
        if sel and upd_tree.exists(sel) and not busy["on"] and sel not in upd_state["results"]:
            uignore_btn.config(state="normal",
                               text=_("Stop ignoring") if sel in ignored_ids() else _("Ignore this app"))
        else:
            uignore_btn.config(state="disabled", text=_("Ignore this app"))
    busy_hooks.append(update_upd_buttons)

    def upd_click(e):
        iid = upd_tree.identify_row(e.y)
        if upd_tree.identify_column(e.x) != "#1" and e.type != tk.EventType.ButtonPress:
            return                        # a click on the name only selects; the box (or a double-click) ticks
        if not iid or busy["on"] or iid in ignored_ids():
            return
        if iid in upd_state["results"]:
            if upd_state["results"][iid][0]:
                return                    # already updated
            del upd_state["results"][iid]  # failed: tick it again to retry
            upd_state["ticked"].add(iid)
            fill_updates()
            return
        upd_state["ticked"] ^= {iid}
        fill_updates()

    def upd_space(e=None):
        sel = upd_tree.focus()
        if sel and not busy["on"] and sel not in upd_state["results"] and sel not in ignored_ids():
            upd_state["ticked"] ^= {sel}
            fill_updates()
        return "break"

    upd_tree.bind("<ButtonRelease-1>", upd_click)
    upd_tree.bind("<Double-Button-1>", upd_click)
    upd_tree.bind("<space>", upd_space)
    upd_tree.bind("<<TreeviewSelect>>", lambda e: update_upd_buttons())

    def toggle_ignore():
        sel = upd_tree.focus()
        if not sel:
            return
        ign = ignored_ids()
        ign ^= {sel}
        set_setting("ignored_updates", sorted(ign))
        upd_state["ticked"].discard(sel)
        save_updates_count()
        fill_updates()

    def save_updates_count():
        ign = ignored_ids()
        left = [u for u in upd_state["list"] if u["id"] not in ign
                and not (upd_state["results"].get(u["id"]) or (False,))[0]]
        set_setting("updates_last", {"count": len(left), "time": time.time()})
        refresh_home()

    def check_app_updates():
        if busy["on"]:                    # e.g. the program list is still loading: check right after it
            root.after(700, check_app_updates)
            return
        upd_state["checked"] = True
        set_busy(True, _("Checking which apps have a newer version (can take a minute)..."))

        def work():
            try:
                events.put(("appupd_list", list_updates()))
            except WingetMissing:
                events.put(("appupd_list", None))
            except Exception as e:
                events.put(("appupd_list", str(e) or e.__class__.__name__))
        threading.Thread(target=work, daemon=True).start()

    def appupd_listed(data):
        if data is None:
            set_busy(False, _("winget isn't on this PC"))
            upd_summary.config(text=_("winget isn't on this PC"))
            if messagebox.askyesno(_("App updates"), _(
                    "To update apps, SPX uses winget, the updater built into Windows 10 and 11. It's missing on this "
                    "PC.\n\nGet it free from the Microsoft Store (it's called App Installer), then check again.\n\n"
                    "Open the Microsoft Store page?")):
                os.startfile(WINGET_STORE_LINK)
            return
        if isinstance(data, str):
            set_busy(False, _("Couldn't check for app updates: {error}").format(error=data))
            messagebox.showwarning(_("App updates"), _("Couldn't check for app updates:\n\n{error}\n\n"
                                                       "Check your internet connection and try again.").format(error=data))
            return
        upd_state["list"], upd_state["results"] = data, {}
        ign = ignored_ids()
        upd_state["ticked"] = {u["id"] for u in data if u["kind"] == "ok" and u["id"] not in ign}
        fill_updates()
        save_updates_count()
        set_busy(False, upd_summary.cget("text"))

    def do_app_updates():
        todo = todo_updates()
        if not todo or busy["on"]:
            return
        root.config(cursor="watch")
        root.update_idletasks()
        try:
            running = running_apps(todo, installed_programs())
        except Exception:
            running = []
        root.config(cursor="")
        if running:
            if not messagebox.askokcancel(_("Close these apps first"), _(
                    "These apps are open:\n\n{names}\n\nSave your work and close them, then press OK. If an app is "
                    "still open, its update may close it or fail.").format(names="\n".join("•  " + n for n in running)),
                    icon="warning"):
                return
        elif not messagebox.askyesno(_("App updates"), _(
                "Update these apps now?\n\n{names}\n\nWindows may ask for permission for some of them.").format(
                    names="\n".join("•  " + u["name"] for u in todo[:12])
                    + ("\n•  ..." if len(todo) > 12 else ""))):
            return

        upd_state["run"] = [u["id"] for u in todo]

        def work():
            for i, u in enumerate(todo, 1):
                events.put(("status", _("Updating {i} of {count}: {name}...").format(i=i, count=len(todo), name=u["name"])))
                ok, code, last = update_app(u["id"])
                note = (_("Updated - restart the PC to finish.") if code == DONE_NEEDS_RESTART else _("Updated"))
                events.put(("appupd_one", (u["id"], ok, note if ok else failure_reason(code, last))))
            events.put(("appupd_done", len(todo)))
        set_busy(True, _("Updating {count} apps...").format(count=len(todo)))
        threading.Thread(target=work, daemon=True).start()

    def appupd_finished(count):
        run = [u for u in upd_state["list"] if u["id"] in upd_state.get("run", ()) and u["id"] in upd_state["results"]]
        ok = sum(1 for u in run if upd_state["results"][u["id"]][0])
        failed = [(u["name"], upd_state["results"][u["id"]][1]) for u in run if not upd_state["results"][u["id"]][0]]
        if ok:
            add_stats(apps_updated=ok)
        save_updates_count()
        fill_updates()
        msg = _("Updated: {ok}  ·  Failed: {failed}").format(ok=ok, failed=len(failed)) if failed else \
            _("Apps updated: {ok}").format(ok=ok)
        set_busy(False, msg)
        utitle.config(text=msg)
        utext.config(text=_("Apps marked ✖ weren't updated - the reason is in the Note column.") + " " + _("Click ✖ to try again."
                            ) if failed else _("Done. Check again any time."))
        if failed:
            messagebox.showwarning(_("App updates"), msg + "\n\n" + "\n".join(
                f"•  {name}: {why}" for name, why in failed[:10]))

    ucheck_btn.config(command=check_app_updates)
    uignore_btn.config(command=toggle_ignore)
    uupd_btn.config(command=do_app_updates)

    # ================= tab 4: big files
    t3 = ttk.Frame(nb, padding=12)
    nb.add(t3, text=_(" 📄  Big files "))
    top3 = ttk.Frame(t3)
    top3.pack(fill="x", pady=(0, 10))
    ttk.Label(top3, text=_("Look in")).pack(side="left")
    folder_var = tk.StringVar(value=HOME)
    ttk.Entry(top3, textvariable=folder_var, width=48).pack(side="left", padx=8)
    ttk.Button(top3, text=_("Browse..."),
               command=lambda: folder_var.set(filedialog.askdirectory(initialdir=folder_var.get())
                                              or folder_var.get())).pack(side="left")
    ttk.Label(top3, text=_("   Bigger than (MB)")).pack(side="left")
    min_var = tk.IntVar(value=200)
    ttk.Spinbox(top3, from_=10, to=100000, increment=50, textvariable=min_var, width=7).pack(side="left", padx=8)
    find_btn = ttk.Button(top3, text=_("Find big files"), style="Accent.TButton")
    find_btn.pack(side="left", padx=6)
    row2 = ttk.Frame(t3)
    row2.pack(fill="x", pady=(0, 10))
    ttk.Label(row2, text=_("Also find:")).pack(side="left")
    dup_btn = ttk.Button(row2, text=_("👯  Duplicates"))
    dup_btn.pack(side="left", padx=(8, 6))
    old_btn = ttk.Button(row2, text=_("📥  Old installers"))
    old_btn.pack(side="left", padx=6)
    empty_btn = ttk.Button(row2, text=_("📂  Empty folders"))
    empty_btn.pack(side="left", padx=6)
    AGES = {_("Any age"): 0, _("Not changed in 6 months"): 182, _("Not changed in 1 year"): 365,
            _("Not changed in 2 years"): 730}
    TYPE_NAMES = {_(t): t for t in [N_("All files")] + list(FILE_TYPES) + [N_("Other")]}   # shown name -> internal
    type_var, age_var = tk.StringVar(value=_("All files")), tk.StringVar(value=_("Any age"))
    ttk.Combobox(row2, textvariable=age_var, state="readonly", width=24, values=list(AGES)).pack(side="right")
    ttk.Combobox(row2, textvariable=type_var, state="readonly", width=22,
                 values=list(TYPE_NAMES)).pack(side="right", padx=6)
    ttk.Label(row2, text=_("Big files:"), style="Muted.TLabel").pack(side="right")
    breakdown = ttk.Label(t3, style="Muted.TLabel", text="")
    breakdown.pack(fill="x", pady=(0, 6))
    dup_groups = {}       # path -> group number, so the last copy of a file is never removed

    big = scrolled_tree(t3, [("size", _("Size"), 95, "e", False), ("date", _("Last changed"), 110, "center", False),
                             ("kind", _("Type"), 120, "w", False), ("verdict", _("Can I delete it?"), 200, "w", False),
                             ("path", _("File"), 480, "w", True)])
    bot3 = ttk.Frame(t3, padding=(0, 10, 0, 0))
    bot3.pack(fill="x")
    ttk.Label(bot3, text=_("Double-click to see the file in Explorer."), style="Muted.TLabel").pack(side="left")
    recycle_btn = ttk.Button(bot3, text=_("♻  Send to Recycle Bin"), style="Accent.TButton")
    recycle_btn.pack(side="right")
    cloud_btn = ttk.Button(bot3, text=_("☁  Make online-only"))
    cloud_btn.pack(side="right", padx=(0, 8))
    big.tag_configure("cloud", foreground="#74c0fc")
    ttk.Button(bot3, text=_("Show in Explorer"),
               command=lambda: [show_in_explorer(big.item(i, "values")[4])
                                for i in big.selection()[:1]]).pack(side="right", padx=8)
    big.bind("<Double-1>", lambda e: [show_in_explorer(big.item(i, "values")[4]) for i in big.selection()[:1]])
    buttons += [find_btn, recycle_btn, dup_btn, old_btn, empty_btn, cloud_btn]

    def do_find_empty():
        folder = folder_var.get()
        if not os.path.isdir(folder):
            messagebox.showerror("SPX", _("That folder does not exist."))
            return
        dup_groups.clear()
        set_busy(True, _("Looking for empty folders in {folder}...").format(folder=folder))
        threading.Thread(target=lambda: events.put(("empty_done", find_empty_folders(folder))), daemon=True).start()

    def show_empty(found):
        breakdown.config(text="")
        big.delete(*big.get_children())
        for mtime, path in found:
            big.insert("", "end", tags=("junk", "emptydir"), values=(
                "0 B", datetime.date.fromtimestamp(mtime).isoformat(), _("Empty folder"),
                _("Nothing inside - safe to remove"), path))
        set_busy(False, _("Found {count} empty folder(s). App folders and anything changed in the last week are "
                          "left alone.").format(count=len(found)) if found else _("No empty folders found."))

    empty_btn.config(command=do_find_empty)

    def do_find_old():
        dl = os.path.join(HOME, "Downloads")
        if not os.path.isdir(dl):
            messagebox.showerror("SPX", _("Couldn't find your Downloads folder."))
            return
        dup_groups.clear()
        folder_var.set(dl)
        set_busy(True, _("Looking for old installers and archives in Downloads..."))
        threading.Thread(target=lambda: events.put(("old_done", find_old_installers(dl))), daemon=True).start()

    def show_old(found):
        breakdown.config(text="")
        big.delete(*big.get_children())
        for size, mtime, path, inst in found:
            big.insert("", "end", tags=("junk" if inst else "user",), values=(
                human(size), datetime.date.fromtimestamp(mtime).isoformat(), _("Installer") if inst else _("Archive"),
                _("Already installed? Safe to remove") if inst else _("Unzipped it already? Then remove"), path))
        total = sum(f[0] for f in found)
        set_busy(False, _("Found {count} installer(s) and archive(s) older than 30 days - {total}.").format(count=len(found), total=human(total))
                 if found else _("No old installers or archives in Downloads."))

    old_btn.config(command=do_find_old)

    def do_find_dups():
        folder = folder_var.get()
        if not os.path.isdir(folder):
            messagebox.showerror("SPX", _("That folder does not exist."))
            return
        set_busy(True, _("Looking for duplicate files in {folder}...").format(folder=folder))
        threading.Thread(target=lambda: events.put(("dup_done", find_duplicates(
            folder, progress=lambda t: events.put(("status", t))))), daemon=True).start()

    def show_dups(groups):
        breakdown.config(text="")
        big.delete(*big.get_children())
        dup_groups.clear()
        wasted = 0
        for g, (size, files) in enumerate(groups, 1):
            wasted += size * (len(files) - 1)
            for i, (mtime, path) in enumerate(files):
                dup_groups[path] = g
                big.insert("", "end", tags=("user" if i == 0 else "junk",), values=(
                    human(size), datetime.date.fromtimestamp(mtime).isoformat(), _("Copy {i} of {count} (#{g})").format(i=i + 1, count=len(files), g=g),
                    _("Oldest copy - keep it") if i == 0 else _("Same file - safe to remove"), path))
        set_busy(False, _("Found {count} file(s) with copies - {wasted} could be freed.").format(count=len(groups), wasted=human(wasted))
                 if groups else _("No duplicate files found (over 1 MB)."))

    def do_find():
        folder = folder_var.get()
        if not os.path.isdir(folder):
            messagebox.showerror("SPX", _("That folder does not exist."))
            return
        try:
            mb = int(min_var.get())
        except (tk.TclError, ValueError):
            mb = 200
        kind, age = TYPE_NAMES.get(type_var.get(), "All files"), AGES.get(age_var.get(), 0)
        set_busy(True, _("Searching {folder} for files over {mb} MB...").format(folder=folder, mb=mb))
        threading.Thread(target=lambda: events.put(("big_done", find_big_files(
            folder, mb * 1024 * 1024, kind=kind, older_days=age))), daemon=True).start()

    def do_online_only():
        rows = [i for i in big.selection() if "cloud" in big.item(i, "tags")]
        if not rows:
            messagebox.showinfo("SPX", _("Select one or more ☁ OneDrive files first. They're marked "
                                       "\"In OneDrive\" in the list."))
            return
        paths = [big.item(i, "values")[4] for i in rows]
        if not messagebox.askyesno(_("Make online-only"),
                                   _("Keep {count} file(s) only in OneDrive?\n\n").format(count=len(paths))
                                   + "\n".join(paths[:8]) + ("\n..." if len(paths) > 8 else "")
                                   + _("\n\nNothing is deleted. The files stay in OneDrive and download again when "
                                     "you open them (you need internet then).")):
            return
        ok = 0
        for i, p in zip(rows, paths):
            if make_online_only(p):
                big.delete(i)
                ok += 1
        refresh_disk()
        status.config(text=_("{ok} of {count} file(s) are now online-only. Windows frees the space in a few seconds.").format(ok=ok, count=len(paths)))

    def do_recycle():
        items = big.selection()
        if not items:
            messagebox.showinfo("SPX", _("Select one or more files in the list first."))
            return
        paths = [big.item(i, "values")[4] for i in items]
        if any("cloud" in big.item(i, "tags") for i in items):
            messagebox.showwarning(_("OneDrive files"), _("Some of these are in OneDrive. Deleting them would delete them "
                                                     "from OneDrive on all your devices too.\n\nTo free the space and "
                                                     "keep them, use ☁ Make online-only instead."))
            return
        folders = {i for i in items if "emptydir" in big.item(i, "tags")}
        blocked = [p for i, p in zip(items, paths) if is_protected(p) or
                   classify(p, i in folders)[0] in ("system", "program", "game", "oldwin")]
        if blocked:
            messagebox.showerror(_("Protected"), _("These belong to Windows or to installed programs and won't be "
                                              "touched. Uninstall the program instead:\n\n") + "\n".join(blocked[:10]))
            return
        if dup_groups:      # duplicates list: always leave at least one copy of every file
            left = {}
            for i in big.get_children():
                pth = big.item(i, "values")[4]
                if pth in dup_groups and i not in items:
                    left[dup_groups[pth]] = True
            all_gone = sorted({dup_groups[p] for p in paths if p in dup_groups and not left.get(dup_groups[p])})
            if all_gone:
                messagebox.showerror("SPX", _("You selected every copy of a file (group {groups}). Keep at least "
                                              "one copy - untick one of them.").format(
                    groups=", ".join(f"#{g}" for g in all_gone[:5])))
                return
        what = _("folder(s)") if folders and len(folders) == len(items) else _("item(s)") if folders else _("file(s)")
        if not messagebox.askyesno(_("Send to Recycle Bin"),
                                   _("Move {count} {what} to the Recycle Bin?\n\n").format(count=len(paths), what=what)
                                   + "\n".join(paths[:10]) + ("\n..." if len(paths) > 10 else "")
                                   + _("\n\nYou can restore them from the Recycle Bin. "
                                     "Space is freed when you empty it.")):
            return
        ok = 0
        for i, p in zip(items, paths):
            is_dir = i in folders
            if is_dir and not is_empty_tree(p):      # something was put in it since the scan
                continue
            try:
                size = 0 if is_dir else os.path.getsize(p)
            except OSError:
                size = 0
            if send_to_recycle_bin(p, expect_dir=is_dir):
                big.delete(i)
                add_stats(recycled_bytes=size)
                ok += 1
        status.config(text=_("Moved {ok} of {count} {what} to the Recycle Bin.").format(ok=ok, count=len(paths), what=what)
                      + ("" if ok == len(paths) else _("  The rest changed since the search, so they were left alone.")))

    find_btn.config(command=lambda: (dup_groups.clear(), do_find()))
    recycle_btn.config(command=do_recycle)
    cloud_btn.config(command=do_online_only)
    dup_btn.config(command=do_find_dups)

    # ================= my stats (stored on this PC only)
    t_stats = ttk.Frame(nb, padding=18)
    nb.add(t_stats, text=_(" 📊  My stats "))
    ttk.Label(t_stats, text=_("Your SPX - all time"), style="Big.TLabel").pack(anchor="w")
    stats_since = ttk.Label(t_stats, style="Muted.TLabel")
    stats_since.pack(anchor="w", pady=(2, 14))
    hero = ttk.Frame(t_stats, style="Card.TFrame", padding=(22, 16))
    hero.pack(fill="x")
    hero_num = ttk.Label(hero, font=("Segoe UI Black", 34), foreground="#51cf66")
    hero_num.pack(anchor="w")
    ttk.Label(hero, text=_("space freed with SPX"), style="Hint.TLabel").pack(anchor="w")
    grid = ttk.Frame(t_stats)
    grid.pack(fill="x", pady=(14, 0))
    stat_cells = {}
    for i, (key, label) in enumerate((("cleans", _("Cleanups")), ("files_deleted", _("Junk files removed")),
                                      ("auto_cleans", _("Weekly auto-cleans")),
                                      ("programs_uninstalled", _("Programs uninstalled")),
                                      ("biggest_clean", _("Biggest single cleanup")),
                                      ("old_windows_freed", _("Old Windows removed")),
                                      ("recycled_bytes", _("Sent to Recycle Bin")), ("opens", _("Times opened")),
                                      ("ram_cleans", _("RAM cleanups")), ("ram_freed", _("RAM freed")))
                                     + ((("apps_updated", _("Apps updated")),) if not STORE else ())):
        card = ttk.Frame(grid, style="Card.TFrame", padding=(16, 12))
        cols = 5 if STORE else 4             # 11 numbers outside the Store build: 4 + 4 + 3 (wide enough for German)
        card.grid(row=i // cols, column=i % cols, sticky="nsew", padx=(0 if i % cols == 0 else 10, 0), pady=(0, 10))
        grid.columnconfigure(i % cols, weight=1, uniform="s")
        num = ttk.Label(card, font=("Segoe UI Semibold", 20))
        num.pack(anchor="w")
        ttk.Label(card, text=label, style="Muted.TLabel").pack(anchor="w")
        stat_cells[key] = num
    ttk.Label(t_stats, style="Muted.TLabel",
              text=_("These stats are saved only on this PC.")).pack(anchor="w", pady=(8, 0))
    BYTE_STATS = {"biggest_clean", "old_windows_freed", "recycled_bytes", "ram_freed"}

    def refresh_my_stats():
        s = get_stats()
        hero_num.config(text=human(s.get("bytes_freed", 0)))
        first = s.get("first_use")
        stats_since.config(text=_("Using SPX since {date:%d %B %Y}").format(date=datetime.date.fromtimestamp(first)) if first
                           else _("Start cleaning to collect stats."))
        for key, lbl in stat_cells.items():
            v = s.get(key, 0)
            lbl.config(text=human(v) if key in BYTE_STATS else f"{int(v):,}")

    # ================= owner (password checked by the stats server)
    owner = {"tab": None, "password": None}

    def build_owner_tab(first=None):
        t_own = ttk.Frame(nb, padding=18)
        nb.add(t_own, text=" 🔒  Owner ")
        top = ttk.Frame(t_own)
        top.pack(fill="x")
        ttk.Label(top, text="SPX - everyone, all time", style="Big.TLabel").pack(side="left")
        own_btn = ttk.Button(top, text="Refresh")
        own_btn.pack(side="right")
        ttk.Button(top, text="Lock", command=lambda: lock_owner()).pack(side="right", padx=8)
        own_updated = ttk.Label(t_own, style="Muted.TLabel")
        own_updated.pack(anchor="w", pady=(2, 12))
        ogrid = ttk.Frame(t_own)
        ogrid.pack(fill="x")
        cells = {}
        for i, (key, label) in enumerate((("installs", "Installs"), ("users_total", "People who used SPX"),
                                          ("active_today", "Active today"), ("active_7d", "Active this week"),
                                          ("active_30d", "Active this month"), ("uninstalled", "Uninstalled SPX"),
                                          ("bytes_freed", "Space freed (everyone)"), ("cleans", "Cleanups"),
                                          ("opens", "App opens"), ("programs_uninstalled", "Programs uninstalled"))):
            card = ttk.Frame(ogrid, style="Card.TFrame", padding=(16, 12))
            card.grid(row=i // 5, column=i % 5, sticky="nsew", padx=(0 if i % 5 == 0 else 10, 0), pady=(0, 10))
            ogrid.columnconfigure(i % 5, weight=1)
            num = ttk.Label(card, font=("Segoe UI Semibold", 20))
            num.pack(anchor="w")
            ttk.Label(card, text=label, style="Muted.TLabel").pack(anchor="w")
            cells[key] = num
        ttk.Label(t_own, text="Daily active users - last 30 days", style="Big.TLabel").pack(anchor="w", pady=(8, 4))
        chart = tk.Canvas(t_own, height=150, highlightthickness=0, bg="#1c1c1c")
        chart.pack(fill="x")
        versions_lbl = ttk.Label(t_own, style="Hint.TLabel")
        versions_lbl.pack(anchor="w", pady=(10, 0))

        def show(data):
            for key, lbl in cells.items():
                v = data.get(key) or 0
                lbl.config(text=human(v) if key == "bytes_freed" else f"{int(v):,}")
            own_updated.config(text=f"Updated {datetime.datetime.now():%H:%M}  ·  only people who allowed "
                                    "anonymous stats are counted")
            owner["data"] = data
            draw_chart()
            vers = data.get("versions") or []
            errs = data.get("errors")
            versions_lbl.config(text="Versions in use:  " + ("   ".join(f"{v['version']}: {v['n']}" for v in vers)
                                                            or "-")
                                + ("" if errs is None else "\nErrors (30 days):  " + ("   ".join(
                                    f"v{e['version']} {error_place(e['line'])}: "
                                    f"{e['n']}x on {e['users']} PC(s), last "
                                    f"{e['last']}" for e in errs[:6]) or "none")))

        def draw_chart(event=None):
            data = owner.get("data") or {}
            chart.delete("all")
            days = data.get("daily") or []
            w, h = max(chart.winfo_width(), 300), 150
            top_n = max([d["users"] for d in days] + [1])
            bw = w / 30
            today = datetime.date.today()
            by_day = {d["day"]: d["users"] for d in days}
            for k in range(30):
                day = (today - datetime.timedelta(days=29 - k)).isoformat()
                n = by_day.get(day, 0)
                bh = (h - 34) * n / top_n
                x = k * bw
                chart.create_rectangle(x + 2, h - 16 - bh, x + bw - 2, h - 16, fill="#4dabf7", width=0)
                if n:
                    chart.create_text(x + bw / 2, h - 20 - bh, text=str(n), fill="#c9d1d9", font=("Segoe UI", 8))
                if k % 5 == 4:
                    chart.create_text(x + bw / 2, h - 6, text=day[5:], fill="#9aa4b2", font=("Segoe UI", 8))
        chart.bind("<Configure>", draw_chart)

        def refresh():
            own_btn.config(state="disabled")
            status.config(text="Loading owner stats...")

            def work():
                try:
                    events.put(("owner_stats", (show, fetch_owner_stats(owner["password"]))))
                except ValueError as e:
                    events.put(("owner_error", str(e)))
            threading.Thread(target=work, daemon=True).start()
        own_btn.config(command=refresh)
        owner["tab"], owner["refresh"], owner["button"] = t_own, refresh, own_btn
        nb.select(t_own)
        if first is not None:
            root.after(80, lambda: show(first))    # after layout, so the chart knows its width
        else:
            refresh()

    def lock_owner():
        if owner["tab"] is not None:
            owner["tab"].destroy()
        owner.update(tab=None, password=None, button=None)
        status.config(text="Owner area locked.")

    def owner_login():
        from tkinter import simpledialog
        if not stats_server_ready():
            messagebox.showinfo("Owner", "The stats server isn't set up in this version of SPX yet.")
            return
        if owner["tab"] is not None:
            nb.select(owner["tab"])
            return
        pw = simpledialog.askstring("Owner login", "Owner password:", show="•", parent=root)
        if not pw:
            return
        status.config(text="Checking password...")

        def work():
            try:
                data = fetch_owner_stats(pw)
                events.put(("owner_ok", (pw, data)))
            except ValueError as e:
                events.put(("owner_error", str(e)))
        threading.Thread(target=work, daemon=True).start()

    # ================= about
    t_about = ttk.Frame(nb, padding=24)
    nb.add(t_about, text=_(" ℹ  About "))
    ttk.Label(t_about, text=APP_LONG, style="Big.TLabel").pack(anchor="w")
    ttk.Label(t_about, text=_("Version {app_version}  ·  made by {publisher}").format(app_version=APP_VERSION, publisher=PUBLISHER),
              style="Muted.TLabel").pack(anchor="w", pady=(2, 14))
    for line in (_("S - Scan: find out what is using your disk and why."),
                 _("P - Purge: remove caches, temp files and leftovers safely."),
                 _("X - eXpand: get your free space back."),
                 "",
                 _("SPX never deletes Windows or program files, skips files that are in use,"),
                 _("sends your own files to the Recycle Bin and keeps a log of everything it removes.")):
        ttk.Label(t_about, text=line, style="Hint.TLabel").pack(anchor="w")
    about_btns = ttk.Frame(t_about)
    about_btns.pack(anchor="w", pady=18)
    ttk.Button(about_btns, text=_("Open log folder"),
               command=lambda: (os.makedirs(LOG_DIR, exist_ok=True), os.startfile(LOG_DIR))).pack(side="left")

    def forget_scans():
        if messagebox.askyesno(_("Forget scan history"), _("SPX remembers folder sizes from your last scan of each drive "
                                                      "(on this PC only) to show what grew.\n\nForget them?")):
            for f in (SCANS_FILE, SPACE_FILE):
                try:
                    os.remove(f)
                except OSError:
                    pass
            growth_lbl.config(text="")
            status.config(text=_("Scan history forgotten."))
    ttk.Button(about_btns, text=_("Forget scan history"), command=forget_scans).pack(side="left", padx=(10, 0))

    def send_feedback():
        body = (f"\n\n\n---\nSPX {APP_VERSION} on Windows {platform.version()}\n("
                + _("Write your idea or the problem above. Screenshots help!") + ")")
        # On many PCs no email app is set up (or email links go to a browser), and then nothing at all happens.
        # So the address is always copied and SPX says what to do, whether or not an email app opened.
        root.clipboard_clear()
        root.clipboard_append(FEEDBACK_EMAIL)
        try:
            os.startfile("mailto:" + FEEDBACK_EMAIL + "?subject=" + urllib.parse.quote(f"SPX {APP_VERSION} feedback")
                         + "&body=" + urllib.parse.quote(body))
        except OSError:
            pass
        messagebox.showinfo("SPX", _("Your email app should open now.\n\nIf it doesn't, the address {email} is copied: "
                                     "paste it into Gmail, Outlook or any email you use and write to us there. "
                                     "Screenshots help!").format(email=FEEDBACK_EMAIL))
    ttk.Button(about_btns, text=_("💬  Send feedback / report a bug"), command=send_feedback).pack(side="left", padx=(10, 0))
    if FROZEN and norm(sys.executable) == norm(INSTALLED_EXE):
        def do_uninstall_self():
            if messagebox.askyesno(_("Uninstall SPX"), _("Remove SPX from this PC?\n\nYour files are not affected.")):
                uninstall(ask=False)
                root.destroy()
        ttk.Button(about_btns, text=_("Uninstall SPX"), command=do_uninstall_self).pack(side="left", padx=10)

    if not STORE:                       # new versions: a Windows notification, or install them by themselves
        upd_row = ttk.Frame(t_about)
        upd_row.pack(anchor="w", pady=(0, 12))
        notify_var = tk.BooleanVar(value=get_settings().get("update_notify", True))
        auto_upd_var = tk.BooleanVar(value=bool(get_settings().get("auto_update")))

        def save_update_options():
            set_setting("update_notify", notify_var.get())
            set_setting("auto_update", auto_upd_var.get())
            if FROZEN and norm(sys.executable) == norm(INSTALLED_EXE):
                threading.Thread(target=set_update_task, args=(notify_var.get() or auto_upd_var.get(),),
                                 daemon=True).start()
        ttk.Checkbutton(upd_row, text=_("Tell me when a new version is out"), variable=notify_var,
                        command=save_update_options).pack(side="left")
        ttk.Checkbutton(upd_row, text=_("Install updates automatically"), variable=auto_upd_var,
                        command=save_update_options).pack(side="left", padx=(18, 0))

    privacy = ttk.Frame(t_about, style="Card.TFrame", padding=(14, 10))
    privacy.pack(fill="x", pady=(4, 0))
    tele_var = tk.BooleanVar(value=get_settings().get("telemetry") is True)

    def toggle_telemetry():
        set_setting("telemetry", tele_var.get())
        if tele_var.get():
            set_setting("consent_version", CONSENT_VERSION)
        if tele_var.get() and not get_settings().get("install_reported"):
            report("install")
            set_setting("install_reported", True)
        status.config(text=_("Anonymous stats ON - thank you!") if tele_var.get() else _("Anonymous stats OFF"))
    ttk.Checkbutton(privacy, text=_("Help improve SPX by sending anonymous usage stats"), variable=tele_var,
                    style="Switch.TCheckbutton", command=toggle_telemetry).pack(anchor="w")
    ttk.Label(privacy, style="Muted.TLabel", wraplength=900, justify="left",
              text=_("Only sent: a random ID, the SPX and Windows version, when SPX is opened, how much space was freed and, if "
                     "something goes wrong, which part of SPX failed. Never your name, files, folders or programs.")).pack(anchor="w", pady=(4, 0))
    legal = ttk.Frame(privacy)
    legal.pack(anchor="w", pady=(6, 0))
    for i, (label, page) in enumerate(((_("Privacy policy"), "privacy"), (_("Terms of use"), "terms"),
                                        (_("Open-source licenses"), "licenses"))):
        if i:
            ttk.Label(legal, text="·", style="Muted.TLabel").pack(side="left", padx=6)
        lk = ttk.Label(legal, text=label, foreground="#22d3ee", cursor="hand2")
        lk.pack(side="left")
        lk.bind("<Button-1>", lambda e, pg=page: os.startfile("https://spxclean.com/" + pg))
    prefs = ttk.Frame(t_about, style="Card.TFrame", padding=(14, 10))
    prefs.pack(fill="x", pady=(10, 0))
    prow = ttk.Frame(prefs)
    prow.pack(anchor="w")
    ttk.Label(prow, text=_("Theme:")).pack(side="left")
    THEMES = {_("Dark"): "dark", _("Light"): "light", _("Same as Windows"): "system"}
    theme_var = tk.StringVar(value=next((k for k, v in THEMES.items() if v == get_settings().get("theme", "dark")),
                                        _("Dark")))
    theme_box = ttk.Combobox(prow, textvariable=theme_var, state="readonly", width=20, values=list(THEMES))
    theme_box.pack(side="left", padx=8)

    def restart_spx():
        cmd = self_command()
        subprocess.Popen(cmd, creationflags=0)
        root.destroy()

    def pick_theme(e=None):
        set_setting("theme", THEMES[theme_var.get()])
        if messagebox.askyesno(_("Theme"), _("SPX needs to restart to change its look. Restart now?")):
            restart_spx()
    theme_box.bind("<<ComboboxSelected>>", pick_theme)
    ttk.Label(prow, text=_("Language:")).pack(side="left", padx=(16, 0))
    LANG_NAMES = {_("Same as Windows"): "auto", **{name: code for code, name in LANGUAGES}}
    lang_var = tk.StringVar(value=next((k for k, v in LANG_NAMES.items() if v == get_settings().get("language", "auto")),
                                       _("Same as Windows")))
    lang_box = ttk.Combobox(prow, textvariable=lang_var, state="readonly", width=20, height=21, values=list(LANG_NAMES))
    lang_box.pack(side="left", padx=8)

    def pick_language(e=None):
        code = LANG_NAMES[lang_var.get()]
        if code == get_settings().get("language", "auto"):
            return
        before = _lang["code"]
        set_setting("language", code)
        set_language(chosen_language())          # ask in the new language
        if messagebox.askyesno(_("Language"), _("SPX needs to restart to change its language. Restart now?")):
            restart_spx()
        else:
            set_language(before)                 # the rest of this window stays as it is until the next start
    lang_box.bind("<<ComboboxSelected>>", pick_language)
    exp_var = tk.BooleanVar(value=explorer_menu_on())

    def toggle_explorer():
        if not FROZEN or not os.path.exists(INSTALLED_EXE):
            exp_var.set(False)
            messagebox.showinfo("SPX", _("Install SPX first (run SPX.exe and choose Install), then turn this on."))
            return
        if not set_explorer_menu(exp_var.get()):
            exp_var.set(not exp_var.get())
            messagebox.showerror("SPX", _("Windows didn't allow the change."))
            return
        status.config(text=_("Right-click 'Analyse with SPX' is ON. On Windows 11 it's under 'Show more options'.")
                      if exp_var.get() else _("Right-click 'Analyse with SPX' is OFF."))
    if not STORE:                       # a Store app's registry entries are private to it: Explorer wouldn't see them
        ttk.Checkbutton(prefs, text=_("Add 'Analyse with SPX' when you right-click a folder"), variable=exp_var,
                        style="Switch.TCheckbutton", command=toggle_explorer).pack(anchor="w", pady=(8, 0))
    keys_label = ttk.Label(prefs, style="Muted.TLabel", text=_("Keyboard: Ctrl+1 to Ctrl+9 switch tabs  ·  F5 scan / refresh  ·  "
                                                "Ctrl+F search programs  ·  Delete removes the selected item  ·  "
                                                "Enter opens  ·  Backspace goes up"))
    keys_label.pack(anchor="w", fill="x", pady=(8, 0))
    # longer translations wrap onto a second line instead of running off the window
    keys_label.bind("<Configure>", lambda e: keys_label.configure(wraplength=max(200, e.width)))
    ttk.Button(t_about, text=_("🔒  Owner login"), command=owner_login).pack(anchor="w", pady=(18, 0))
    ttk.Label(t_about, text=_("© {year} {publisher}. All rights reserved.").format(year=datetime.date.today().year, publisher=PUBLISHER),
              style="Muted.TLabel").pack(side="bottom", anchor="w")

    nb.bind("<<NotebookTabChanged>>", lambda e: refresh_my_stats() if nb.select() == str(t_stats) else None, add="+")
    refresh_my_stats()
    update_total()

    # ================= first launch: ask about anonymous stats (only once)
    def ask_consent():
        if get_settings().get("telemetry") is not None or not stats_server_ready():
            return
        yes = messagebox.askyesno(
            _("Help improve SPX?"),
            _("Can SPX send anonymous usage stats?") + "\n\n" + _("Only sent: a random ID, the SPX and Windows version, when SPX is opened, how much space was freed and, if "
                     "something goes wrong, which part of SPX failed. Never your name, files, folders or programs.") + "\n\n"
            + _("You can change this anytime in the About tab."))
        set_setting("telemetry", yes)
        if yes:
            set_setting("consent_version", CONSENT_VERSION)
        tele_var.set(yes)
        if yes:
            report("install")
            set_setting("install_reported", True)
            report("open")
    # ================= updates
    upd = {"busy": False}

    def start_update_check(manual=False):
        if upd["busy"]:
            return
        if not UPDATE_REPO:
            if manual:
                messagebox.showinfo("SPX", _("Updates aren't set up in this version of SPX."))
            return
        upd["busy"] = True
        if manual:
            status.config(text=_("Checking for updates..."))

        def work():
            try:
                events.put(("update_found", (check_for_update(), manual)))
            except (OSError, ValueError) as e:
                events.put(("update_found", (None, manual and _("Couldn't check for updates: {e}").format(e=e))))
        threading.Thread(target=work, daemon=True).start()

    def start_update_download(info):
        set_busy(True, _("Downloading SPX {version}...").format(version=info['version']))

        def progress(got, total):
            if total:
                events.put(("status", _("Downloading SPX {version}...  {got}%").format(version=info['version'], got=got * 100 // total)))

        def work():
            try:
                events.put(("update_ready", download_update(info, progress)))
            except (OSError, ValueError) as e:
                events.put(("update_failed", str(e)))
        threading.Thread(target=work, daemon=True).start()

    if not STORE:                       # Store copies are updated by the Microsoft Store
        ttk.Button(about_btns, text=_("Check for updates"),
                   command=lambda: start_update_check(manual=True)).pack(side="left", padx=(10, 0))
    for old in glob.glob(j(TEMP, "SPX-update-*.exe*")):     # leftovers of a finished update
        try:
            os.remove(old)
        except OSError:
            pass
    if FROZEN and not STORE:
        root.after(3000, start_update_check)

    if not get_settings().get("welcomed") and load_json(STATS_FILE).get("opens", 0) > 1:
        set_setting("welcomed", True)       # people updating from an older SPX already know it
    add_stats(opens=1)
    if get_settings().get("telemetry") is True:
        report("open")
    elif get_settings().get("welcomed"):
        root.after(800, ask_consent)

    # ================= messages from worker threads
    pump_errors = {}          # report each crash line once per session

    def maybe_ask_share(freed):
        """After the first BIG clean (1 GB+), once ever: a quiet offer to copy the download link for a friend."""
        if freed < 1024 ** 3 or get_settings().get("share_asked"):
            return
        set_setting("share_asked", True)
        if messagebox.askyesno(_("Know someone with a full PC?"),
                               _("SPX just freed {freed}.\n\nIf a friend's PC is full too, SPX is free for them as well. "
                                 "Copy the download link so you can paste it to them?\n\n(SPX only asks this once.)").format(freed=human(freed))):
            root.clipboard_clear()
            root.clipboard_append("https://spxclean.com/?ref=share")
            status.config(text=_("Link copied - paste it in a message to a friend. Thanks!"))

    def pump():
        try:
            while True:
                kind, data = events.get_nowait()
                if kind == "status":
                    status.config(text=data)
                elif kind == "row":
                    scanned["done"] = True
                    refresh_row(data)
                elif kind == "scan_done":
                    total = sum(c.size for c in cats if not c.skipped_reason)
                    more = sum(c.size for c in cats if c.skipped_reason)
                    set_busy(False, _("Scan finished. Found {total} that can be cleaned.").format(total=human(total))
                             + ("  " + _("{more} more is skipped for now - the list says why.").format(more=human(more))
                                if more else ""))
                elif kind == "ram_list":
                    fill_ram(data)
                elif kind == "quick_done":
                    total, files, (rfreed, _t, _s, _c), skipped = data
                    add_stats(cleans=1, bytes_freed=total, files_deleted=files, biggest_clean=total,
                              ram_cleans=1, ram_freed=rfreed)
                    refresh_disk(); refresh_ram_meter(); refresh_home()
                    msg = (_("Done! Freed {total} of disk space ({files:,} junk files) and {ram} of RAM.").format(
                        total=human(total), files=files, ram=human(rfreed)) if rfreed >= 50 * 1024 ** 2 else
                        _("Done! Freed {total} of disk space ({files:,} junk files).").format(total=human(total), files=files))
                    set_busy(False, msg)
                    # say what was left alone and why, so the number matches what the scans showed
                    if skipped:
                        msg += "\n\n" + _("Not cleaned this time ({size}):").format(
                            size=human(sum(s for _n, _r, s in skipped))) + "\n" + "\n".join(
                            f"  • {n}: {human(s)}  ({r})" for n, r, s in sorted(skipped, key=lambda x: -x[2])) + \
                            "\n\n" + (_("Close those programs, then click Clean my PC again.") if STORE else
                                        _("Close those programs, or use Deep clean mode for the ones that need admin, "
                                          "then click Clean my PC again."))
                    messagebox.showinfo(_("Clean my PC"), msg)
                elif kind == "ram_done":
                    freed, trimmed, standby, cache_cleared = data
                    refresh_ram_meter()
                    load_ram_list()
                    add_stats(ram_cleans=1, ram_freed=freed)
                    if freed >= 50 * 1024 ** 2:
                        msg = _("Freed {freed} of RAM.").format(freed=human(freed))
                    else:
                        msg = _("Your RAM was already in good shape - there was almost nothing to free.")
                    if standby and cache_cleared >= 50 * 1024 ** 2:
                        msg += _(" Also cleared {cache_cleared} of Windows' memory cache.").format(cache_cleared=human(cache_cleared))
                    set_busy(False, msg)
                    messagebox.showinfo(_("RAM cleaner"), msg)
                elif kind == "clean_done":
                    freed, deleted, failed, logname = data
                    refresh_disk()
                    add_stats(cleans=1, bytes_freed=freed, files_deleted=deleted, biggest_clean=freed)
                    report("clean", freed)
                    msg = _("Freed {freed} ({deleted:,} files).").format(freed=human(freed), deleted=deleted)
                    if failed:
                        msg += _(" {failed:,} files were in use and were skipped.").format(failed=failed)
                    set_busy(False, msg)
                    messagebox.showinfo(_("Done"), msg)
                    maybe_ask_share(freed)
                    do_scan()
                elif kind == "du_done":
                    sizes, kinds, errors = data
                    whole_drive = len(du_state["root"].rstrip("\\")) <= 2
                    if whole_drive:
                        total, used, _x = shutil.disk_usage(du_state["root"])
                    else:                      # one folder (Explorer right-click): its own size, nothing hidden
                        used = sizes.get(du_state["root"], sum(kinds.values()))
                    prev = save_scan(du_state["root"], sizes, dict(kinds), used)
                    if whole_drive and norm(du_state["root"]).rstrip("\\") == norm(SYSDRIVE).rstrip("\\"):
                        record_space(sizes)          # a full analysis of drive C is also today's Space history note
                    info = []
                    if prev:
                        days = (time.time() - prev["time"]) / DAY
                        when = _("earlier today") if days < 1 else _("yesterday") if days < 2 else \
                            _("{n} days ago").format(n=int(round(days)))
                        change = used - prev.get("used", used)
                        grew = scan_growth(prev, sizes, du_state["root"])
                        info.append(_("Since your last scan ({when}): {change}").format(
                            when=when, change=("+" if change >= 0 else "-") + human(abs(change)))
                                    + ("" if not grew else _(".  Grew most: ") + "  ·  ".join(
                                        f"{p}  {'+' if d >= 0 else '-'}{human(abs(d))}" for p, d in grew[:3])))
                    if errors:
                        info.append((_("SPX couldn't look inside {count:,} folder(s) - Windows protects them, so their "
                                       "size is counted as Protected.") if whole_drive else
                                     _("SPX couldn't look inside {count:,} folder(s) - Windows protects them."))
                                    .format(count=len(errors))
                                    + ("" if admin or STORE else " " + _("Deep clean mode can see more.")))
                    growth_lbl.config(text="\n".join(info))
                    threading.Thread(target=lambda d=du_state["root"]: events.put(
                        ("health", (d, drive_health(d)))), daemon=True).start()
                    hidden = used - sum(kinds.values())
                    if hidden > 0:
                        kinds["hidden"] = hidden
                    du_state["sizes"], du_state["kinds"] = sizes, kinds
                    du_show(du_state["root"])
                    draw_breakdown()
                    safe = kinds.get("junk", 0) + kinds.get("recycle", 0)
                    text = (_("{used} used") if whole_drive else _("{used} in this folder")).format(used=human(used)) + \
                        _("  ·  {safe} junk you can delete").format(safe=human(safe))
                    if kinds.get("oldwin"):
                        text += _("  ·  {oldwin} old Windows backup").format(oldwin=human(kinds['oldwin']))
                    summary_lbl.config(text=text)
                    set_busy(False, _("Done. Double-click a folder to look inside. Colours show what's safe to delete.")
                                    + ("" if admin or STORE else _("  Tip: 'Deep clean mode' also shows inside protected folders.")))
                elif kind == "du_deleted":
                    path, freed, deleted, failed = data
                    add_stats(cleans=1, bytes_freed=freed, files_deleted=deleted, biggest_clean=freed)
                    report("clean", freed)
                    subtract_size(j(path, "x"), freed) if os.path.isdir(path) else subtract_size(path, freed)
                    du_state["kinds"]["junk"] = max(du_state["kinds"].get("junk", 0) - freed, 0)
                    du_show(du_state["cur"])
                    draw_breakdown()
                    refresh_disk()
                    msg = _("Freed {freed} ({deleted:,} files).").format(freed=human(freed), deleted=deleted) + (
                        _(" {failed:,} in use were skipped.").format(failed=failed) if failed else "")
                    set_busy(False, msg)
                elif kind == "oldwin_info":
                    info = data
                    set_busy(False, "")
                    if not info:
                        messagebox.showinfo("SPX", _("There is no old Windows backup on this PC anymore."))
                        continue
                    size = (du_state["sizes"] or {}).get(OLD_WIN, 0)
                    facts = (_("Old Windows backup  ({size})\nMade on {created:%d %B %Y} by a Windows update.\nWindows "
                               "deletes it by itself around {auto:%d %B %Y}.\n\n").format(size=human(size), created=info['created'], auto=info['auto']))
                    if info["personal"]:
                        n = sum(c for _, c, _ in info["personal"])
                        where = "\n".join(_("  • {p}  ({c:,} files, {s})").format(p=p, c=c, s=human(s)) for p, c, s in info["personal"][:8])
                        answer = messagebox.askyesnocancel(
                            _("Personal files found!"),
                            facts + _("⚠ It still contains {n:,} of your personal files:\n{where}\n\nThey will be deleted forever "
                                      "with it. Copy anything you need first.\n\nYes = remove anyway    No = show me the files   "
                                      " Cancel = do nothing").format(n=n, where=where),
                            icon="warning")
                        if answer is None:
                            continue
                        if answer is False:
                            subprocess.Popen(["explorer", info["personal"][0][0]])
                            continue
                    elif not messagebox.askyesno(
                            _("Remove old Windows"),
                            facts + _("✔ No personal files were found inside it.\n\n"
                            "After removing it you can no longer go back to your previous Windows "
                            "version - only do this if your PC works fine.\n\n"
                            "Windows will ask for permission. Removing can take a few minutes.\n\n"
                            "Remove it now?")):
                        continue
                    set_busy(True, _("Removing the old Windows backup - this can take a few minutes..."))
                    threading.Thread(target=lambda: events.put(
                        ("oldwin_done", run_self_as_admin("--remove-old-windows"))), daemon=True).start()
                elif kind == "oldwin_done":
                    refresh_disk()
                    if data is None:
                        set_busy(False, _("Cancelled - Windows did not get permission."))
                    elif not os.path.isdir(OLD_WIN):
                        size = (du_state["sizes"] or {}).get(OLD_WIN, 0)
                        add_stats(old_windows_freed=size, bytes_freed=size, biggest_clean=size)
                        report("old_windows", size)
                        subtract_size(j(OLD_WIN, "x"), size)
                        du_state["sizes"].pop(OLD_WIN, None)
                        du_state["kinds"].pop("oldwin", None)
                        du_show(du_state["cur"] if os.path.isdir(du_state["cur"]) else du_state["root"])
                        draw_breakdown()
                        set_busy(False, _("Old Windows removed - {size} freed.").format(size=human(size)))
                        messagebox.showinfo(_("Done"), _("The old Windows backup was removed. {size} freed.").format(size=human(size)))
                    else:
                        set_busy(False, _("The old Windows backup could not be removed."))
                        log_file = latest_old_windows_log()
                        details = ""
                        if log_file:
                            try:
                                details = "\n".join(open(log_file, encoding="utf-8").read().splitlines()[-8:])
                            except OSError:
                                pass
                        reason = {3: _("SPX did not get administrator rights.")}.get(data, _("Windows refused to remove it."))
                        if messagebox.askyesno(_("Old Windows not removed"),
                                               _("{reason}\n\nWhat happened:\n{details}\n\nTip: restart your PC and try again.\n\nOpen the full "
                                                 "log?").format(reason=reason, details=details),
                                               icon="warning") and log_file:
                            os.startfile(log_file)
                elif kind == "appupd_list":
                    appupd_listed(data)
                elif kind == "appupd_one":
                    upd_state["results"][data[0]] = (data[1], data[2])
                    fill_updates()
                elif kind == "appupd_done":
                    appupd_finished(data)
                elif kind == "progs":
                    progs_state["list"] = data
                    fill_programs()
                    status.config(text=_("{count} programs. Measuring the ones that don't report a size...").format(count=len(data)))
                elif kind == "update_found":
                    info, manual = data
                    upd["busy"] = False
                    if info is None:
                        if isinstance(manual, str):
                            status.config(text=manual)
                            messagebox.showwarning("SPX", manual)
                        elif manual:
                            status.config(text=_("You have the latest version of SPX ({app_version}).").format(app_version=APP_VERSION))
                            messagebox.showinfo("SPX", _("You have the latest version of SPX ({app_version}).").format(app_version=APP_VERSION))
                        continue
                    if busy["on"]:
                        continue          # don't interrupt a cleanup; it will be offered next time
                    if get_settings().get("telemetry") is None and stats_server_ready():
                        root.after(4000, lambda d=data: events.put(("update_found", d)))
                        continue          # the first-launch stats question is still open: ask after it
                    notes = _("\n\nWhat's new:\n{notes}").format(notes=info['notes']) if info["notes"] else ""
                    if messagebox.askyesno(_("Update available"),
                                           _("SPX {version} is available (you have {app_version}).{notes}\n\nUpdate now? SPX will "
                                             "restart. Your stats and settings are kept.").format(version=info['version'], app_version=APP_VERSION, notes=notes)):
                        start_update_download(info)
                    else:
                        status.config(text=_("SPX {version} is available - About → Check for updates.").format(version=info['version']))
                elif kind == "update_ready":
                    status.config(text=_("Installing the update..."))
                    # the setup (2.11+): only a progress bar, no questions, and SPX opens again when it's done
                    subprocess.Popen([data, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/LAUNCH"], creationflags=NO_WINDOW)
                    root.after(300, root.destroy)
                elif kind == "update_failed":
                    set_busy(False, _("Update failed."))
                    messagebox.showerror("SPX", _("The update couldn't be downloaded.\n\n{data}").format(data=data))
                elif kind == "owner_ok":
                    owner["password"], first = data
                    status.config(text=_("Owner area unlocked."))
                    build_owner_tab(first or {})
                elif kind == "owner_stats":
                    show, stats = data
                    if owner.get("button") is None:      # locked meanwhile
                        continue
                    owner["button"].config(state="normal")
                    show(stats or {})
                    status.config(text=_("Owner stats loaded."))
                elif kind == "owner_error":
                    if owner.get("button"):
                        owner["button"].config(state="normal")
                    status.config(text=data)
                    messagebox.showerror(_("Owner"), data)
                elif kind == "progs_done":
                    progs_state["list"] = data
                    fill_programs()
                    msg = _("{count} programs installed.").format(count=len(data))
                    pending = progs_state["pending"]
                    batch = progs_state.pop("batch_finished", None)
                    if batch:
                        still = {p["name"] for p in data}
                        gone = [p for p in batch if p["name"] not in still]
                        size = sum(p["size"] for p in gone)
                        msg = _("✔ {count} of {count2} programs uninstalled ({size}).").format(count=len(gone), count2=len(batch), size=human(size))
                        if len(gone) < len(batch):
                            msg += _(" Still installed: ") + ", ".join(p["name"] for p in batch if p["name"] in still) + "."
                        if gone:
                            add_stats(programs_uninstalled=len(gone), bytes_freed=size)
                            report("uninstall_program", size)
                            refresh_disk()
                            progs_state["msg"] = msg
                            label = gone[0]["name"] if len(gone) == 1 else _("The {count} programs you uninstalled").format(count=len(gone))
                            threading.Thread(target=lambda g=gone, n=label: events.put(
                                ("leftovers", (n, list({x[0]: x for p in g for x in find_leftovers(p)}.values())))),
                                daemon=True).start()
                            continue
                    if pending:
                        progs_state["pending"] = None
                        if any(p["name"] == pending for p in data):
                            msg = (_("{pending} is still installed - if its uninstaller is still open, finish it and press "
                                     "Refresh.").format(pending=pending))
                        else:
                            msg = _("✔ {pending} was uninstalled.").format(pending=pending)
                            size = progs_state.get("pending_size", 0)
                            add_stats(programs_uninstalled=1, bytes_freed=size)
                            report("uninstall_program", size)
                            refresh_disk()
                            gone = progs_state.get("pending_prog")
                            if gone:
                                progs_state["msg"] = msg       # shown when the leftovers check finishes
                                threading.Thread(target=lambda g=gone: events.put(
                                    ("leftovers", (g["name"], find_leftovers(g)))), daemon=True).start()
                                continue
                    set_busy(False, msg)
                elif kind == "leftovers":
                    name, left = data
                    total = sum(s for _, s in left)
                    if left and messagebox.askyesno(
                            _("Leftovers found"), _("{name} left {count} folder(s) behind ({total}):\n\n").format(name=name, count=len(left), total=human(total))
                            + "\n".join(f"{human(s):>9}   {pth}" for pth, s in left[:10])
                            + _("\n\nSend them to the Recycle Bin? (Settings or saves inside them will be removed "
                              "too - you can restore them from the Recycle Bin.)")):
                        ok = 0
                        for pth, s in left:
                            if send_to_recycle_bin(pth, expect_dir=True):
                                ok += s
                        add_stats(recycled_bytes=ok)
                        refresh_disk()
                        progs_state["msg"] = _("Moved {ok} of {name}'s leftovers to the Recycle Bin.").format(ok=human(ok), name=name)
                    set_busy(False, progs_state.pop("msg", _("✔ {pending} was uninstalled.").format(pending=name)))
                elif kind == "health":
                    drive, h = data
                    if h:
                        state, media, model = h
                        word = {"Healthy": _("✔ Healthy"), "Warning": _("⚠ Warning - back up your files"),
                                "Unhealthy": _("✖ Failing - back up your files now")}.get(state, state)
                        colour = {"Healthy": "#51cf66", "Warning": "#ffd43b", "Unhealthy": "#ff6b6b"}.get(state, "")
                        kind_txt = media if media in ("SSD", "HDD") else "disk"
                        if norm(drive)[:2] == norm(SYSDRIVE)[:2]:
                            health_lbl.config(text=_("Disk health: {word}  ({kind_txt})").format(word=word, kind_txt=kind_txt), foreground=colour)
                        if norm(drive)[:2] == norm(du_state["root"])[:2] and du_state["sizes"] and state != "Healthy":
                            growth_lbl.config(text=(growth_lbl.cget("text") + "\n" + _(
                                "Drive {drive} health ({model}): {word}").format(drive=drive[:2], model=model,
                                                                                   word=word)).strip())
                elif kind == "sig":
                    sig_cache[data[0]] = data[1]
                    update_prog_detail()
                elif kind == "batch_ask":
                    name, nxt, answer = data
                    answer.put(messagebox.askyesno(
                        _("Next program"), _("{name} still shows as installed.\n\nIf its uninstaller is still open, finish it "
                                          "first.\n\nGo on to the next one ({nxt})?\n\nNo = stop here.").format(name=name, nxt=nxt)))
                elif kind == "batch_done":
                    progs_state["batch_finished"] = progs_state.pop("batch", [])
                    if data:
                        messagebox.showinfo("SPX", _("These uninstallers couldn't be started:\n\n") + "\n".join(data)
                                            + _("\n\nWindows Apps settings will open - uninstall them from there."))
                        os.startfile("ms-settings:appsfeatures")
                    root.after(1500, load_programs)
                elif kind == "unins_done":
                    name, started = data
                    if not started:
                        set_busy(False, _("Couldn't start the uninstaller for {name}.").format(name=name))
                        progs_state["pending"] = None
                        p = progs_state.get("pending_prog") or {}
                        exe = uninstaller_exe(p.get("uninstall", ""))
                        loc = (p.get("location") or "").strip().strip('"')
                        if exe and not os.path.exists(exe):
                            why = (_("Its uninstaller file is missing:\n{exe}\n\n").format(exe=exe)
                                   + (_("The program's folder is gone too, so it was probably deleted by hand. ")
                                      if loc and not os.path.isdir(loc) else "")
                                   + _("What you can do:\n"
                                     "1. Install the program again (same version if you can), then uninstall it "
                                     "normally - this cleans up properly.\n"
                                     "2. Or try Windows Apps settings, which opens now."))
                        elif STORE:
                            why = _("Windows couldn't start its uninstaller (it may need permission, or it's damaged).\n\n"
                                    "You can uninstall it from Windows Apps settings, which opens now.")
                        else:
                            why = (_("Windows couldn't start its uninstaller (it may need permission, or it's damaged).\n\n"
                                   "What you can do:\n1. Try again in Deep clean mode.\n"
                                   "2. Or uninstall it from Windows Apps settings, which opens now."))
                        messagebox.showinfo(_("Uninstaller problem"), f"{name}\n\n{why}")
                        os.startfile("ms-settings:appsfeatures")
                    else:
                        root.after(1500, load_programs)   # give the uninstaller a moment to finish up
                elif kind == "empty_done":
                    show_empty(data)
                elif kind == "big_done":
                    big.delete(*big.get_children())
                    by_type, old = {}, 0
                    for size, mtime, path, cloud in data:
                        k = classify(path, False)[0]
                        by_type[file_type(path)] = by_type.get(file_type(path), 0) + size
                        if time.time() - mtime > 365 * DAY:
                            old += size
                        if cloud:
                            big.insert("", "end", tags=("cloud",), values=(
                                human(size), datetime.date.fromtimestamp(mtime).isoformat(), _("☁ OneDrive"),
                                _("In OneDrive - make it online-only"), path))
                            continue
                        big.insert("", "end", tags=(k,), values=(
                            human(size), datetime.date.fromtimestamp(mtime).isoformat(),
                            KINDS[k][0], KINDS[k][1], path))
                    total = sum(by_type.values())
                    breakdown.config(text=(_("{total} in {count} files:  ").format(total=human(total), count=len(data))
                        + "  ·  ".join(f"{_(t)} {human(s)}" for t, s in sorted(by_type.items(), key=lambda x: -x[1]))
                        + (_("   |   Not changed in a year: {old}").format(old=human(old)) if old else "")) if data else "")
                    set_busy(False, _("Found {count} big file(s).").format(count=len(data)))
                elif kind == "dup_done":
                    show_dups(data)
                elif kind == "old_done":
                    show_old(data)
        except queue.Empty:
            pass
        except Exception:                 # one bad event must never stop SPX from handling the rest
            import traceback
            try:
                with open_log("error") as f:
                    traceback.print_exc(file=f)
            except OSError:
                pass
            # anonymous crash report (only if the user said yes to stats): just the code line number
            line = error_code(traceback.extract_tb(sys.exc_info()[2]))
            if not pump_errors.get(line):
                pump_errors[line] = True
                report("error", line)
            set_busy(False, _("Something went wrong. Please try again."))
        root.after(100, pump)

    nb.bind("<<NotebookTabChanged>>",
            lambda e: (refresh_ram_meter(), load_ram_list()) if nb.select() == str(t_ram) else None, add="+")
    pump()
    if theme == "light":
        recolour_for_light(root)
        nb.bind("<<NotebookTabChanged>>", lambda e: root.after(50, lambda: recolour_for_light(root)), add="+")

    # ---------------- tab names must fit: in longer languages (Portuguese, Russian...) or on a small screen the nine
    # names are wider than the window and Tk cuts them off. Then the icons go (about 30 px each), names stay whole.
    tab_full = {t: nb.tab(t, "text") for t in nb.tabs()}

    def tab_short(text):
        words = text.strip().split(" ", 1)
        return " " + words[1].strip() + " " if len(words) == 2 and is_icon(words[0]) else text

    tab_fit = {"width": 0}

    def fit_tabs(event=None):
        width = nb.winfo_width()
        if width < 100 or width == tab_fit["width"]:
            return
        tab_fit["width"] = width
        use_short = tab_row_width(nb, list(tab_full.values())) > width
        for t, text in tab_full.items():
            want = tab_short(text) if use_short else text
            if nb.tab(t, "text") != want:
                nb.tab(t, text=want)
    nb.bind("<Configure>", fit_tabs, add="+")

    # ---------------- keyboard shortcuts
    tab_list = list(nb.tabs())

    def key_tab(n):
        if n < len(tab_list):
            nb.select(tab_list[n])
    for n in range(9):
        root.bind_all(f"<Control-Key-{n + 1}>", lambda e, n=n: key_tab(n))

    def key_refresh(e=None):
        if busy["on"]:
            return
        cur = nb.select()
        if cur == str(t_du):
            du_measure()
        elif cur == str(t_prog) and upd_state["shown"]:
            check_app_updates()
        elif cur == str(t_prog):
            load_programs()
        elif cur == str(t3):
            find_btn.invoke()
        elif cur == str(t1):
            scan_btn.invoke()
    root.bind_all("<F5>", key_refresh)
    big.bind("<Delete>", lambda e: busy["on"] or do_recycle())
    prog.bind("<Delete>", lambda e: busy["on"] or str(unins_btn.cget("state")) == "disabled" or do_uninstall())
    du.bind("<Return>", lambda e: du_open())
    du.bind("<BackSpace>", lambda e: up_btn.invoke())
    big.bind("<Return>", lambda e: [show_in_explorer(big.item(i, "values")[4]) for i in big.selection()[:1]])

    def focus_search(e=None):
        nb.select(t_prog)
        show_view("prog")
        root.after(50, lambda: prog_search_entry.focus_set())
    root.bind_all("<Control-f>", focus_search)

    # ---------------- first run: what SPX does
    if not get_settings().get("welcomed"):
        def welcome():
            set_setting("welcomed", True)
            messagebox.showinfo(
                _("Welcome to SPX"),
                _("SPX shows what fills your PC and helps you free space safely.\n\n"
                "•  Nothing is deleted until you click a button and say yes.\n"
                "•  Windows and program files are protected - SPX won't delete them.\n"
                "•  Your own files go to the Recycle Bin, so you can get them back.\n"
                "•  Everything is checked on this PC. Your files and programs are never sent anywhere.\n\n"
                "Tip: Ctrl+1 to Ctrl+9 switch tabs, F5 scans the tab you're on.") if STORE else
                _("SPX shows what fills your PC and helps you free space safely.\n\n"
                "•  Nothing is deleted until you click a button and say yes.\n"
                "•  Windows and program files are protected - SPX won't delete them.\n"
                "•  Your own files go to the Recycle Bin, so you can get them back.\n"
                "•  Everything is checked on this PC. Your files and programs are never sent anywhere.\n\n"
                "Deep clean mode (button at the top) asks Windows for administrator rights. You only need it "
                "to clean Windows' own temp files and update downloads, and to look inside protected folders.\n\n"
                "Tip: Ctrl+1 to Ctrl+9 switch tabs, F5 scans the tab you're on."))
            if get_settings().get("telemetry") is None:
                ask_consent()
        root.after(700, welcome)
    if "--ram" in sys.argv:              # open the RAM cleaner tab straight away
        root.after(300, lambda: nb.select(t_ram))
    if "--analyse" in sys.argv:          # start the drive analysis straight away
        root.after(300, du_measure)
    if "--analyse-folder" in sys.argv:   # Explorer: right-click a folder → Analyse with SPX
        i = sys.argv.index("--analyse-folder")
        folder = sys.argv[i + 1] if i + 1 < len(sys.argv) else ""
        if os.path.isdir(folder):
            def start_folder():
                du_state.update(root=os.path.abspath(folder), sizes=None, kinds={}, cur=None)
                du_scan_btn.config(text=_("Analyse again"))
                nb.select(t_du)
                du_measure()
            root.after(300, start_folder)
    if "--programs" in sys.argv:         # open the Programs tab straight away
        root.after(300, lambda: nb.select(t_prog))
    if "--updates" in sys.argv and not STORE:   # open Programs → App updates straight away
        root.after(300, open_app_updates)
    if "--stats" in sys.argv:            # open the My stats tab straight away
        root.after(300, lambda: nb.select(t_stats))
    if "--about" in sys.argv:            # open the About tab straight away
        root.after(300, lambda: nb.select(t_about))

    # Space history: note free space now, and measure the drive once a day in the background (read-only),
    # a while after opening so starting SPX stays quick
    try:
        record_space()
    except Exception:
        pass

    def daily_snapshot():
        if snapshot_due() and not busy["on"]:
            threading.Thread(target=lambda: take_snapshot() if snapshot_due() else None, daemon=True).start()
    root.after(90 * 1000, daily_snapshot)
    root.mainloop()


def run_scan_report():
    admin, procs = is_admin(), running_processes()
    total = 0
    for c in make_categories():
        scan_category(c, admin, procs)
        flag = f"  [{c.skipped_reason}]" if c.skipped_reason else ""
        print(f"{c.name:32} {len(c.files):>7} files {human(c.size):>10}{flag}")
        if not c.skipped_reason:
            total += c.size
    print(f"\nCan be cleaned now: {human(total)}  (nothing was deleted)")


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--scan" in args:
        run_scan_report()
    elif "--auto" in args:
        run_auto_clean(force="--force" in args)
    elif "--uninstall" in args:
        uninstall(ask="--quiet" not in args)
    elif "--check-update" in args:    # the daily update check (scheduled task)
        background_update_check(force="--force" in args)
    elif "--update" in args:
        finish_update()
    elif "--install" in args:
        install()
    elif "--remove-old-windows" in args:
        sys.exit(remove_old_windows())
    else:
        if FROZEN and not STORE and norm(sys.executable) != norm(INSTALLED_EXE) and "--portable" not in args:
            offer_install()
        run_gui()
