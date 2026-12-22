"""Measuring drives and folders, treemap layout, big files, duplicates, empty folders,
old installers, excluded and protected folders.

Part of SPX, moved out of spx.py. See spxlib/__init__.py for how names are shared."""
import ctypes
import hashlib
import os
import shutil
import subprocess
import time
from ctypes import wintypes

import spx as S
from spx import _, DAY, HOME, human, j, N_, NO_WINDOW, norm, PROTECTED, PROTECTED_FILES, REPARSE_POINT, SYSDRIVE, walk_files


# -------------------------------------------------------------- disk usage
def start_geometry(root, base_w=1180, base_h=760):
    """Window size that grows with the display scale (125%, 150%...) but always fits on the screen
    above the taskbar, centred. Small laptops (1366x768) get a window that fits instead of one cut off."""
    try:
        scale = max(1.0, root.winfo_fpixels("1i") / 96)
    except Exception:
        scale = 1.0
    left, top, right, bottom = 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()
    try:
        rect = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x30, 0, ctypes.byref(rect), 0):   # SPI_GETWORKAREA
            left, top, right, bottom = rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        pass
    w = min(int(base_w * scale), right - left - 16)
    h = min(int(base_h * scale), bottom - top - 16)
    x, y = left + (right - left - w) // 2, top + max((bottom - top - h) // 2 - 8, 0)
    return f"{w}x{h}+{x}+{y}"


def list_drives():
    """Local hard drives and USB drives (no network or CD drives), system drive first."""
    k = ctypes.windll.kernel32
    mask, found = k.GetLogicalDrives(), []
    for i in range(26):
        if mask >> i & 1:
            d = chr(65 + i) + ":\\"
            if k.GetDriveTypeW(ctypes.c_wchar_p(d)) in (2, 3):   # removable, fixed
                try:
                    shutil.disk_usage(d)        # skips empty card readers
                except OSError:
                    continue
                found.append(d)
    found.sort(key=lambda d: (norm(d) != norm(SYSDRIVE), d))
    return found or [SYSDRIVE]


def _list_folder(folder):
    """Read one folder: (bytes of its own files, [(file path, size)], [sub-folders], could_read).
    Same rules as walk_files: links/junctions are never followed, online-only cloud files take no space here."""
    total, files, subs = 0, [], []
    try:
        with os.scandir(folder) as it:
            for e in it:
                try:
                    if e.is_symlink():
                        continue
                    st = e.stat(follow_symlinks=False)
                    attrs = getattr(st, "st_file_attributes", 0)
                    if attrs & REPARSE_POINT:
                        continue
                    if e.is_dir(follow_symlinks=False):
                        subs.append(e.path)
                    elif not attrs & 0x00441000:
                        total += st.st_size
                        files.append((e.path, st.st_size))
                except OSError:
                    continue
    except OSError:
        return 0, [], [], False
    return total, files, subs, True


MEASURE_THREADS = 8      # reading folders is mostly waiting for the disk: several at once is much faster


def measure_tree(root, progress=None):
    """Return ({folder: total_size}, {kind: bytes}, [folders it couldn't read]) for root and every folder below it.
    Folders are read several at a time (threads), and each folder's files are added up once, not file by file."""
    import queue
    from concurrent.futures import ThreadPoolExecutor
    root = os.path.abspath(root)
    own = {root: 0}           # bytes of the files directly in each folder
    kinds = {}
    errors = []
    count = running = 0
    next_report = 25000
    try:
        if os.path.islink(root) or getattr(os.lstat(root), "st_file_attributes", 0) & REPARSE_POINT:
            return {root: 0}, {}, []     # the folder itself is a link to somewhere else - don't measure that
    except OSError:
        return {root: 0}, {}, []
    results = queue.SimpleQueue()

    def read(folder):
        try:
            results.put((folder, _list_folder(folder)))
        except Exception:                         # never leave the loop below waiting forever
            results.put((folder, (0, [], [], False)))

    with ThreadPoolExecutor(MEASURE_THREADS) as pool:
        pool.submit(read, root)
        waiting = 1
        while waiting:
            d, (total, files, subs, ok) = results.get()
            waiting -= 1
            if not ok:
                errors.append(d)
                continue
            for sub in subs:
                pool.submit(read, sub)
            waiting += len(subs)
            if files:
                if d == root:         # files directly in the measured folder: each one can be special (pagefile...)
                    for path, size in files:
                        k = S.classify(path, False)[0]
                        kinds[k] = kinds.get(k, 0) + size
                else:
                    k = S.classify(d)[0]
                    kinds[k] = kinds.get(k, 0) + total
                own[d] = own.get(d, 0) + total
                running += total
                count += len(files)
                if progress and count >= next_report:
                    next_report = count + 25000
                    progress(_("Measuring {root} ... {count:,} files, {running} so far").format(
                        root=root, count=count, running=human(running)))
    # each folder hands its total to its parent once, deepest folders first (instead of once per file)
    sizes = dict(own)
    levels = {}
    for d in own:
        levels.setdefault(d.count("\\"), set()).add(d)
    for depth in range(max(levels), -1, -1):
        for d in list(levels.get(depth, ())):
            if d == root or len(d) <= len(root):
                continue
            parent = os.path.dirname(d)
            if parent not in sizes:
                sizes[parent] = 0
                levels.setdefault(parent.count("\\"), set()).add(parent)
            sizes[parent] += sizes[d]
    return sizes, kinds, errors


def squarify_rects(sizes, x, y, w, h):
    """Treemap layout ("squarified"): boxes with areas proportional to sizes (biggest first), as close to
    squares as possible so they're easy to read. Returns [(x, y, w, h)] in the same order."""
    total = sum(sizes)
    if total <= 0 or w <= 0 or h <= 0:
        return []
    areas = [s * w * h / total for s in sizes]
    rects = []

    def worst(row, side):
        s = sum(row)
        return max(max(side * side * r / (s * s), (s * s) / (side * side * r)) for r in row)
    i = 0
    while i < len(areas):
        side = min(w, h)
        row = [areas[i]]
        i += 1
        while i < len(areas) and worst(row + [areas[i]], side) <= worst(row, side):
            row.append(areas[i])
            i += 1
        s = sum(row)
        if w >= h:                       # a column on the left
            cw = s / h if h else 0
            cy = y
            for r in row:
                rh = r / cw if cw else 0
                rects.append((x, cy, cw, rh))
                cy += rh
            x, w = x + cw, w - cw
        else:                            # a row along the top
            rh = s / w if w else 0
            cx = x
            for r in row:
                rw = r / rh if rh else 0
                rects.append((cx, y, rw, rh))
                cx += rw
            y, h = y + rh, h - rh
    return rects


def list_children(folder, sizes):
    """Children of folder as (size, name, path, is_dir), biggest first."""
    out = []
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return out
    for e in entries:
        try:
            st = e.stat(follow_symlinks=False)
            link = e.is_symlink() or getattr(st, "st_file_attributes", 0) & REPARSE_POINT
            if link:
                continue
            if e.is_dir(follow_symlinks=False):
                out.append((sizes.get(e.path, 0), e.name, e.path, True))
            else:
                out.append((st.st_size, e.name, e.path, False))
        except OSError:
            continue
    out.sort(reverse=True)
    return out


CLOUD_TAG = 0x9000001A            # IO_REPARSE_TAG_CLOUD (OneDrive etc.); low bits of the second nibble vary
CLOUD_ONLY = 0x00400000 | 0x00040000 | 0x00001000     # recall-on-access / recall-on-open / offline
FILE_TYPES = {
    N_("Videos"): {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v", ".flv", ".mts", ".ts"},
    N_("Pictures"): {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".heic", ".raw", ".cr2", ".nef", ".psd", ".tif", ".tiff", ".webp"},
    N_("Music & audio"): {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".wma"},
    N_("Archives & disk images"): {".zip", ".rar", ".7z", ".iso", ".img", ".tar", ".gz", ".vhd", ".vhdx"},
    N_("Installers"): {".exe", ".msi", ".msix", ".msixbundle", ".appx"},
    N_("Documents"): {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt", ".txt", ".epub"},
}


def file_type(path):
    ext = os.path.splitext(path)[1].lower()
    for name, exts in FILE_TYPES.items():
        if ext in exts:
            return name
    return N_("Other")


def is_cloud(st):
    return getattr(st, "st_file_attributes", 0) & REPARSE_POINT and \
        (getattr(st, "st_reparse_tag", 0) & 0xFFFF0FFF) == CLOUD_TAG


def walk_files_cloud(root):
    """Like walk_files, but also goes into OneDrive-style cloud folders. Yields (path, size, mtime, cloud).
    Files that are online-only (not on this PC) are skipped - they take no space here."""
    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            try:
                st = e.stat(follow_symlinks=False)
                attrs = getattr(st, "st_file_attributes", 0)
                cloud = is_cloud(st)
                if attrs & REPARSE_POINT and not cloud:
                    continue                      # junctions and symlinks: never followed
                if EXCLUDED and is_excluded(e.path):
                    continue
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                elif not attrs & CLOUD_ONLY:
                    yield e.path, st.st_size, st.st_mtime, bool(cloud)
            except OSError:
                continue


def find_big_files(folder, min_bytes, limit=300, kind="All files", older_days=0):
    cutoff = time.time() - older_days * DAY if older_days else None
    found = [(s, m, p, c) for p, s, m, c in walk_files_cloud(folder)
             if s >= min_bytes and (kind == "All files" or file_type(p) == kind) and (not cutoff or m < cutoff)]
    found.sort(reverse=True)
    return found[:limit]


def make_online_only(path):
    """Ask OneDrive to keep the file only in the cloud (Windows' supported way to free the space)."""
    r = subprocess.run(["attrib", "-P", "+U", path], capture_output=True, creationflags=NO_WINDOW)
    return r.returncode == 0


INSTALLER_EXT = {".exe", ".msi", ".msix", ".msixbundle", ".appx"}
ARCHIVE_EXT = {".zip", ".rar", ".7z", ".iso", ".img", ".tar", ".gz"}


def is_empty_tree(path):
    """True if a folder holds no files at all (empty sub-folders are fine) and contains no links."""
    try:
        with os.scandir(path) as it:
            for e in it:
                if e.is_symlink() or getattr(e.stat(follow_symlinks=False), "st_file_attributes", 0) & REPARSE_POINT:
                    return False
                if not e.is_dir(follow_symlinks=False) or not is_empty_tree(e.path):
                    return False
    except OSError:
        return False
    return True


def find_empty_folders(folder, min_age_days=7, limit=500):
    """Top-most empty folders below `folder` (nested empty ones count as one).
    Skips app data, links, hidden/system, protected and must-keep folders, and anything changed recently."""
    found, now = [], time.time()
    skip_names = {"appdata", ".git", "node_modules", "$recycle.bin", "system volume information"}

    def visit(d):
        if len(found) >= limit:
            return
        try:
            entries = list(os.scandir(d))
        except OSError:
            return
        for e in entries:
            try:
                # dot-folders (.vscode, .thumbnails...) belong to programs, like AppData
                if not e.is_dir(follow_symlinks=False) or e.name.lower() in skip_names or e.name.startswith("."):
                    continue
                st = e.stat(follow_symlinks=False)
                attrs = getattr(st, "st_file_attributes", 0)
                if attrs & (REPARSE_POINT | 0x2 | 0x4):        # link, hidden, system
                    continue
                if is_protected(e.path) or is_excluded(e.path):
                    continue
                if is_core_folder(e.path):      # never offered itself, but look inside it
                    visit(e.path)
                elif is_empty_tree(e.path):
                    if now - st.st_mtime >= min_age_days * 86400:
                        found.append((st.st_mtime, e.path))
                else:
                    visit(e.path)
            except OSError:
                continue
    visit(folder)
    return sorted(found)[:limit]


def find_old_installers(folder, days=30, min_bytes=1024 * 1024, limit=300):
    """Installers and archives in Downloads not changed for `days` days: [(size, mtime, path, is_installer)]."""
    cutoff = time.time() - days * 86400
    found = []
    for p, s, m in walk_files(folder):
        ext = os.path.splitext(p)[1].lower()
        if s >= min_bytes and m < cutoff and (ext in INSTALLER_EXT or ext in ARCHIVE_EXT) and not is_protected(p):
            found.append((s, m, p, ext in INSTALLER_EXT))
    found.sort(reverse=True)
    return found[:limit]


def _file_hash(path, first_only=False):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        if first_only:
            h.update(f.read(64 * 1024))
        else:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
    return h.hexdigest()


def find_duplicates(folder, min_bytes=1024 * 1024, limit=200, progress=None):
    """Groups of files with exactly the same content: [(size, [(mtime, path), ...]), ...], most wasted space first.
    Compares size, then the first 64 KB, then the whole file - so only true copies are grouped."""
    by_size = {}
    for p, s, m in walk_files(folder):
        if s >= min_bytes and not is_protected(p):
            by_size.setdefault(s, []).append((m, p))
    groups = []
    candidates = [(s, files) for s, files in by_size.items() if len(files) > 1]
    for n, (size, files) in enumerate(candidates):
        if progress and n % 20 == 0:
            progress(_("Comparing files... {n:,}/{count:,}").format(n=n, count=len(candidates)))
        for stage in (True, False):          # quick check on the start of the file, then the full content
            buckets = {}
            for m, p in files:
                try:
                    buckets.setdefault(_file_hash(p, stage), []).append((m, p))
                except OSError:
                    pass
            files = [f for b in buckets.values() if len(b) > 1 for f in b]
            if not stage:
                groups += [(size, sorted(b)) for b in buckets.values() if len(b) > 1]
    groups.sort(key=lambda g: -g[0] * (len(g[1]) - 1))
    return groups[:limit]


EXCLUDED = []          # folders the user told SPX never to touch (settings "exclusions")


def load_exclusions():
    """Returns False (and keeps the list it had) if the settings file is locked."""
    s = S.get_settings()
    if S.SETTINGS_FILE in S._unread:
        return False
    EXCLUDED[:] = [norm(x).rstrip("\\") for x in s.get("exclusions", []) if x]
    return True


def is_excluded(path):
    p = norm(path).rstrip("\\")
    return any(p == e or p.startswith(e + "\\") for e in EXCLUDED)


def is_protected(path):
    p = norm(path)
    if os.path.basename(p) in PROTECTED_FILES or p.rstrip("\\") == norm(SYSDRIVE).rstrip("\\"):
        return True
    return any(p == r or p.startswith(r + "\\") for r in PROTECTED)


def is_core_folder(path):
    """Folders that must stay even if their contents may go (Documents, AppData, Users ...)."""
    p = norm(path).rstrip("\\")
    home = norm(HOME)
    core = {home, j(home, "appdata"), j(home, "appdata", "local"), j(home, "appdata", "roaming"),
            j(home, "appdata", "locallow"), j(home, "appdata", "local", "packages"),
            j(norm(SYSDRIVE), "users")}
    if p in core:
        return True
    parent, name = os.path.dirname(p), os.path.basename(p)
    if parent == home and (name in S.USER_DIRS or name.startswith("onedrive")):
        return True
    return parent == j(norm(SYSDRIVE), "users")   # any user's profile folder
