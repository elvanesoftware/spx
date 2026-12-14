"""Build SPX and its setup:  py tools\\make_setup.py

1. PyInstaller one-folder build from SPX.spec  -> dist\\SPX\\ (SPX.exe + _internal, no UPX)
2. Inno Setup 6 (installer\\spx.iss)            -> dist\\SPX-Setup-<version>.exe  (+ a copy as dist\\SPX-Setup.exe)
Options: --no-build  only re-make the setup from the existing dist\\SPX folder."""
import glob, os, re, shutil, subprocess, sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(HERE)
version = re.search(r'APP_VERSION = "([\d.]+)"', open("spx.py", encoding="utf-8").read()).group(1)
if "--no-build" not in sys.argv:
    subprocess.run([sys.executable, "-m", "PyInstaller", "SPX.spec", "--noconfirm", "--clean"], check=True)
assert os.path.isfile(os.path.join("dist", "SPX", "SPX.exe")), "dist\\SPX\\SPX.exe missing"
iscc = next((p for p in glob.glob(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"))
             + glob.glob(r"C:\Program Files*\Inno Setup 6\ISCC.exe")), None)
assert iscc, "Inno Setup 6 not found (winget install JRSoftware.InnoSetup)"
subprocess.run([iscc, "/Q", f"/DAppVersion={version}", os.path.join("installer", "spx.iss")], check=True)
out = os.path.join("dist", f"SPX-Setup-{version}.exe")
shutil.copy2(out, os.path.join("dist", "SPX-Setup.exe"))
print(f"built {out} ({os.path.getsize(out) / 1048576:.1f} MB) and dist\\SPX-Setup.exe")
