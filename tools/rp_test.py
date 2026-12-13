import sys, subprocess, os, tempfile
sys.path.insert(0, sys.argv[1]); import spx
print("is_admin:", spx.is_admin(), "-> returns", spx.create_restore_point("SPX test"))
captured = {}
real = subprocess.run
def fake(cmd, **k):   # capture the exact command SPX would run, don't run it
    captured["cmd"] = cmd; return subprocess.CompletedProcess(cmd, 0)
spx.is_admin = lambda: True; spx.subprocess.run = fake
spx.create_restore_point("SPX: before uninstalling Bob's App")
ps = captured["cmd"][-1]; print(ps)
f = os.path.join(tempfile.gettempdir(), "rp_check.ps1"); open(f, "w").write(ps)
chk = f"$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile('{f}',[ref]$null,[ref]$e); 'parse errors: ' + $e.Count"
print(real(["powershell", "-NoProfile", "-Command", chk], capture_output=True, text=True).stdout.strip())
# also show how PowerShell receives the -Command argument: echo the parsed drive expression
print(real(["powershell", "-NoProfile", "-Command", "($env:SystemDrive + '\\')"], capture_output=True, text=True).stdout.strip())
os.remove(f)
