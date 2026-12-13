import sys, winreg
sys.path.insert(0, sys.argv[1]); import spx
with winreg.CreateKey(winreg.HKEY_CURRENT_USER, spx.RUN_KEY) as k:
    winreg.SetValueEx(k, "SPX_Test_Entry", 0, winreg.REG_SZ, r'"C:\Windows\notepad.exe"')
try:
    it = next(i for i in spx.startup_items() if i["value"] == "SPX_Test_Entry")
    print("found, on =", it["enabled"])
    spx.set_startup(it, False); print("after turn off, reads as on =", spx._approved_state(it["hive"], "Run", "SPX_Test_Entry"))
    spx.set_startup(it, True);  print("after turn on,  reads as on =", spx._approved_state(it["hive"], "Run", "SPX_Test_Entry"))
    hklm = {"hive": winreg.HKEY_LOCAL_MACHINE, "sub": "Run", "value": "SPX_Test_Entry"}
    try:
        spx.set_startup(hklm, False); print("HKLM write worked (admin)")
    except PermissionError:
        print("all-users entry without admin -> PermissionError (shows the Deep clean mode message)")
finally:
    for key in (spx.RUN_KEY, spx.APPROVED_KEY + r"\Run"):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, "SPX_Test_Entry")
        except OSError:
            pass
    print("test entry removed:", not any(i["value"] == "SPX_Test_Entry" for i in spx.startup_items()))
