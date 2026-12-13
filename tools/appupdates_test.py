"""Tests for spxlib/appupdates.py:  py tools\\appupdates_test.py   (add --no-live to skip the real winget run)"""
import os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import spx

EN = ("\r   - \r   \\ \r   | \r"
      "Name                                Id                    Version         Available    Source\r\n"
      "----------------------------------------------------------------------------------------------\r\n"
      "Mozilla Firefox (x64 en-US)         Mozilla.Firefox       134.0.1         162.0        winget\r\n"
      "Unity Hub 3.7.0                     Unity.UnityHub        < 3.21.0.65535  4.0.3.65535  winget\r\n"
      "Microsoft Visual C++ v14 Redistri…  Microsoft.VCRedist.2015+.x64 14.50.35719.0 14.52.37029.0 winget\r\n"
      "SPX Clean                           ElvaneSoftware.SPXClean 2.9.1       2.10.0       winget\r\n"
      "19 upgrades available.\r\n"
      "2 package(s) have version numbers that cannot be determined. Use --include-unknown to see all results.\r\n")
DE = EN.replace("Name                                Id                    Version         Available    Source",
                "Name                                ID                    Version         Verfügbar    Quelle") \
       .replace("19 upgrades available.", "19 Aktualisierungen verfügbar.")

for label, text in (("English", EN), ("German", DE)):
    rows = spx.parse_upgrade_table(text)
    ids = [r["id"] for r in rows]
    assert ids == ["Mozilla.Firefox", "Unity.UnityHub", "Microsoft.VCRedist.2015+.x64", "ElvaneSoftware.SPXClean"], (label, ids)
    hub = rows[1]
    assert hub["version"] == "< 3.21.0.65535" and hub["available"] == "4.0.3.65535", hub
    assert rows[0]["name"] == "Mozilla Firefox (x64 en-US)" and rows[0]["source"] == "winget", rows[0]
    assert rows[2]["version"] == "14.50.35719.0", rows[2]
print("parser: English and German tables OK")

def u(pid, old, new):
    return {"id": pid, "name": pid, "version": old, "available": new}

cases = [(u("Mozilla.Firefox", "134.0.1", "162.0"), "ok"),
         (u("OBSProject.OBSStudio", "30.0.2", "33.0.3"), "major"),
         (u("Microsoft.VCRedist.2015+.x64", "14.50", "14.52"), "system"),
         (u("Oracle.VirtualBox", "7.0.20", "7.2.22"), "major"),
         (u("RARLab.WinRAR", "7.13.0", "7.23.0"), "ok"),
         (u("Unity.UnityHub", "< 3.21.0.65535", "4.0.3.65535"), "major"),
         (u("Unity.Unity.2022", "2022.3.20f1", "2022.3.62f3"), "major"),
         (u("Python.Python.3.13", "3.13.1", "3.13.17"), "ok")]
for upd, want in cases:
    got = spx.classify_update(upd)
    assert got == want, (upd["id"], got, want)
print("classify_update: OK")

r = spx.failure_reason(0x8A150101, "")
assert "close" in r.lower(), r
assert spx.failure_reason(-1978334975, "") == r          # same code as a signed 32-bit number
assert spx.failure_reason(12345, "Installer failed with exit code: 1603") == "Installer failed with exit code: 1603"
assert spx.failure_reason(12345, "")                      # never empty
print("failure_reason: OK")

# running_apps: py.exe / python.exe is running right now (this script)
me = os.path.basename(sys.executable).lower()
progs = [{"name": "Python Test", "location": os.path.dirname(sys.executable), "icon": sys.executable}]
assert spx.running_apps([{"name": "Python Test", "id": "x"}], progs) == ["Python Test"], spx.running_apps(
    [{"name": "Python Test", "id": "x"}], progs)
assert spx.running_apps([{"name": "Not Installed App", "id": "y"}], progs) == []
print("running_apps: OK (found", me + ")")

if "--no-live" not in sys.argv:
    assert spx.winget_path(), "winget not found on this PC"
    live = spx.list_updates()
    assert isinstance(live, list)
    assert all(" " not in x["id"] and x["kind"] in ("ok", "major", "system") for x in live), live
    assert not any(x["id"] == "ElvaneSoftware.SPXClean" for x in live)
    print(f"live: {len(live)} updates:", ", ".join(f"{x['name']} {x['version']}->{x['available']} [{x['kind']}]" for x in live))

    old = spx.winget_path
    spx.winget_path = lambda: None
    try:
        spx.list_updates(); raise AssertionError("no WingetMissing")
    except spx.WingetMissing:
        print("no winget -> WingetMissing: OK")
    finally:
        spx.winget_path = old
print("all appupdates tests passed")
