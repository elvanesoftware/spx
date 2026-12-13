"""Space history ('Where did my space go?'), scan growth and disk health.

Part of SPX, moved out of spx.py. See spxlib/__init__.py for how names are shared."""
import datetime
import os
import shutil
import subprocess
import time

import spx as S
from spx import j, NO_WINDOW, norm, SYSDRIVE, walk_files, WINDIR


# ---------------------------------------------------------------- space history
# One note per day: free space, plus the size of every big folder (when SPX measured the drive that day).
# Kept on this PC only, last 60 days. About -> 'Forget scan history' deletes it.
SPACE_FILE = j(S.INSTALL_DIR, "space_history.json")
SPACE_MIN = 50 * 2 ** 20            # folders under 50 MB are not remembered / not reported


def space_days():
    """The saved days, oldest first: [{"date": "2026-12-10", "time", "free", "used", "total", "folders"?}]."""
    days = S.load_json(S.SPACE_FILE).get("days", [])
    return [d for d in days if isinstance(d, dict) and d.get("date")]


def record_space(sizes=None):
    """Note today's free space on the Windows drive, and its folder sizes if a measure_tree() result is given."""
    try:
        total, used, free = shutil.disk_usage(SYSDRIVE)
    except OSError:
        return
    day = {"date": datetime.date.today().isoformat(), "time": time.time(), "free": free, "used": used, "total": total}
    if sizes:
        root = norm(SYSDRIVE).rstrip("\\")
        depth0 = root.count("\\")
        big = [(k, v) for k, v in sizes.items() if v >= SPACE_MIN and norm(k).rstrip("\\").count("\\") - depth0 <= 7]
        day["folders"] = dict(sorted(big, key=lambda x: -x[1])[:3000])
    with S._file_lock:
        days = [d for d in S.load_json(S.SPACE_FILE).get("days", []) if isinstance(d, dict) and d.get("date")]
        old = next((d for d in days if d["date"] == day["date"]), None)
        if old and "folders" in old and "folders" not in day:
            day["folders"], day["folders_time"] = old["folders"], old.get("folders_time", old["time"])
        elif "folders" in day:
            day["folders_time"] = day["time"]
        days = sorted([d for d in days if d["date"] != day["date"]] + [day], key=lambda d: d["date"])[-60:]
        S.save_json(S.SPACE_FILE, {"days": days})


def snapshot_due():
    """True if there is no folder snapshot for today yet."""
    today = datetime.date.today().isoformat()
    return not any(d["date"] == today and d.get("folders") for d in space_days())


def take_snapshot(progress=None):
    """Measure the Windows drive and note it in the space history (read-only, takes a minute)."""
    sizes, _k, _e = S.measure_tree(SYSDRIVE, progress)
    S.record_space(sizes)
    return sizes


def explain_changes(changes):
    """{folder: bytes changed, counting everything inside it} -> [(folder, change)], biggest first.
    Each change is listed once, at the deepest folder: a parent only shows what its listed sub-folders don't
    already explain (so 'Documents +6 GB' is not listed again when 'Documents\\Game\\builds +6 GB' is)."""
    out = []
    for sign in (1, -1):
        part = {p: d for p, d in changes.items() if d * sign >= SPACE_MIN}    # smaller ones can't be listed
        listed = {}
        for p in sorted(part, key=lambda x: -x.count("\\")):          # deepest folders first
            pre = p.rstrip("\\") + "\\"
            rest = part[p] - sum(d for q, d in listed.items() if q.startswith(pre))
            if rest * sign >= SPACE_MIN:
                listed[p] = rest
        out += listed.items()
    return sorted(out, key=lambda x: -abs(x[1]))


def compare_folders(old, new):
    """What grew or shrank between two folder snapshots: [(folder, change)]. A folder missing from one snapshot
    was under 50 MB (or gone) then, so it counts as 0."""
    root = norm(SYSDRIVE).rstrip("\\")
    changes = {}
    for p in set(old) | set(new):
        if norm(p).rstrip("\\") != root:
            changes[p] = new.get(p, 0) - old.get(p, 0)
    return explain_changes(changes)


def recent_changes(hours=7 * 24, progress=None):
    """Files written in the last `hours` on the Windows drive, added up per folder: [(folder, bytes)].
    Works without any history (it only sees new and changed files, not deleted ones). Windows' own files are
    left out: updates rewrite them without the drive really filling up, so they'd look like growth."""
    cut = time.time() - hours * 3600
    root = os.path.abspath(SYSDRIVE)
    depth0 = norm(root).rstrip("\\").count("\\")
    windows = norm(WINDIR).rstrip("\\") + "\\"
    sums, count = {}, 0
    for path, size, mtime in walk_files(root, skip_excluded=False):
        count += 1                         # every file looked at, so the count keeps moving inside C:\Windows too
        if progress and count % 10000 == 0:
            progress(count)
        if norm(path).startswith(windows) or os.path.basename(path).lower() in (
                "pagefile.sys", "hiberfil.sys", "swapfile.sys"):
            continue
        if mtime < cut or size <= 0:
            continue
        d = os.path.dirname(path)
        while len(d.rstrip("\\")) > len(root.rstrip("\\")):          # every folder above the file, not C:\ itself
            if d.count("\\") - depth0 <= 7:
                sums[d] = sums.get(d, 0) + size
            d = os.path.dirname(d)
        if os.path.dirname(path).rstrip("\\") == root.rstrip("\\"):      # a file right in C:\ (hiberfil.sys...)
            sums[path] = sums.get(path, 0) + size
    return explain_changes(sums)


def drive_health(drive):
    """('Healthy' / 'Warning' / 'Unhealthy', 'SSD', model) for the disk holding this drive letter, or None."""
    ps = (f"$p=Get-Partition -DriveLetter '{drive[0]}' -ErrorAction Stop; $d=Get-PhysicalDisk | Where-Object "
          "{ $_.DeviceId -eq [string]$p.DiskNumber }; if($d){ Write-Output ($d.HealthStatus.ToString() + '|' + "
          "$d.MediaType.ToString() + '|' + $d.FriendlyName) }")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                           text=True, timeout=30, creationflags=NO_WINDOW)
        parts = r.stdout.strip().split("|")
        return tuple(parts) if len(parts) == 3 and parts[0] else None
    except (OSError, subprocess.SubprocessError):
        return None
