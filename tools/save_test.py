"""Several SPX copies saving at the same time must never crash or lose the file:  py tools\\save_test.py [appdir]"""
import json, os, subprocess, sys, tempfile, time

APP = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = """
import sys, time; sys.path.insert(0, sys.argv[1]); import spx
end, n, bad = time.time() + 5, 0, 0
while time.time() < end:
    d = spx.load_json(sys.argv[2])
    if d.get("marker") != 1: bad += 1
    try: spx.save_json(sys.argv[2], {"marker": 1, "x": "y" * 3000}); n += 1
    except OSError as e: print("CRASH", type(e).__name__); break
print("saves", n, "unreadable", bad)
"""
d = tempfile.mkdtemp(prefix="spx_save_"); f = os.path.join(d, "stats.json")
json.dump({"marker": 1}, open(f, "w"))
ps = [subprocess.Popen([sys.executable, "-c", WORK, APP, f], stdout=subprocess.PIPE, text=True) for _ in range(4)]
out = [p.communicate()[0].strip().replace("\n", " | ") for p in ps]
print("\n".join(out))
ok = all("CRASH" not in o and "saves" in o and o.endswith("unreadable 0") for o in out) and json.load(open(f)).get("marker") == 1
left = [n for n in os.listdir(d) if n != "stats.json"]
print("left-over temp files:", left)
for n in os.listdir(d): os.remove(os.path.join(d, n))
os.rmdir(d)

# a file that stays locked: SPX must not crash, must not overwrite it, and must not clean without the exclusions
import ctypes                                                                               # noqa: E402
sys.path.insert(0, APP); import spx; from spxlib import autoclean                           # noqa: E402,E702
d = tempfile.mkdtemp(prefix="spx_lock_")
spx.INSTALL_DIR, spx.SETTINGS_FILE, spx.STATS_FILE = d, os.path.join(d, "settings.json"), os.path.join(d, "stats.json")
START = {"install_id": "x", "exclusions": ["C:\\Keep"], "language": "ro"}
json.dump(START, open(spx.SETTINGS_FILE, "w")); json.dump({"opens": 7}, open(spx.STATS_FILE, "w"))
k = ctypes.WinDLL("kernel32"); k.CreateFileW.restype = ctypes.c_void_p
checks = []
spx.load_exclusions(); checks.append(("exclusions read", len(spx.EXCLUDED) == 1))
hs = [k.CreateFileW(f, 0x80000000, 0, None, 3, 0, None) for f in (spx.SETTINGS_FILE, spx.STATS_FILE)]    # share: none
cleaned = []
spx.LOG_DIR, autoclean.AUTO_STAMP = os.path.join(d, "logs"), os.path.join(d, "stamp")    # never the real ones
spx.make_categories = lambda *a, **kw: cleaned.append(1) or []
spx.snapshot_due = lambda: False
spx.report = lambda *a, **kw: None
spx.set_setting("language", "de"); spx.add_stats(opens=1)
autoclean.run_auto_clean(force=True)
checks += [("locked: nothing cleaned", not cleaned), ("locked: exclusions kept", len(spx.EXCLUDED) == 1)]
for h in hs: k.CloseHandle(ctypes.c_void_p(h))
checks += [("locked: settings not overwritten", json.load(open(spx.SETTINGS_FILE)) == START),
           ("locked: stats not overwritten", json.load(open(spx.STATS_FILE)) == {"opens": 7})]
spx.set_setting("language", "de"); spx.add_stats(opens=1)
checks += [("works again afterwards", spx.get_settings()["language"] == "de" and spx.get_settings()["exclusions"] == START["exclusions"]
            and spx.get_stats()["opens"] == 8),
           ("no temp files", sorted(os.listdir(d)) == ["settings.json", "stats.json"])]
for name, good in checks: print("  PASS " if good else "  FAIL ", name)
for n in os.listdir(d): os.remove(os.path.join(d, n))
os.rmdir(d)
ok = ok and not left and all(g for _, g in checks)
print("OK" if ok else "FAILED"); sys.exit(0 if ok else 1)
