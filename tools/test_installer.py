"""Install / update / uninstall test for SPX - safe to run on your own PC.

Every place SPX installs to (program folder, Desktop + Start menu shortcuts, Apps list entry, weekly task,
Explorer right-click menu, old-version folders) is redirected to a throw-away test location, so the real
installed SPX is never touched.

Run:  py tools\\test_installer.py
"""
import os, sys, shutil, subprocess, tempfile, time, winreg

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import spx  # noqa: E402

T = tempfile.mkdtemp(prefix="spx-installer-test-")
FAKE_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\SPX-InstallerTest"
real = {"dir": spx.INSTALL_DIR, "key": spx.UNINSTALL_KEY}

spx.INSTALL_DIR = os.path.join(T, "Programs", "SPX")
spx.INSTALLED_EXE = os.path.join(spx.INSTALL_DIR, "SPX.exe")
spx.LOG_DIR = os.path.join(spx.INSTALL_DIR, "logs")
spx.DESKTOP = os.path.join(T, "Desktop")
spx.START_MENU = os.path.join(T, "StartMenu")
spx.UNINSTALL_KEY = FAKE_KEY
spx.TASK_NAME = "SPX-InstallerTest-task"
spx.UPDATE_TASK = "SPX-InstallerTest-update"
spx.SETTINGS_FILE = os.path.join(spx.INSTALL_DIR, "settings.json")
spx.STATS_FILE = os.path.join(spx.INSTALL_DIR, "stats.json")
spx.LEGACY_TASK = "SPX-InstallerTest-legacy"
spx.LEGACY_DIR = os.path.join(T, "legacy")
spx.OLD_SPX_DIR = os.path.join(T, "old-spx-2.0")
spx.EXPLORER_KEY = r"Software\Classes\Directory\shell\SPXAnalyse-InstallerTest"
spx.report = lambda *a, **k: None
for d in (spx.DESKTOP, spx.START_MENU):
    os.makedirs(d)

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"  ({detail})" if detail else ""))


def reg_value(name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, FAKE_KEY) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def fake_download(version, src=r"C:\Windows\System32\PING.EXE"):
    """A stand-in for a downloaded SPX.exe of a given version (ping.exe: small, real, can 'run' for a while)."""
    path = os.path.join(T, f"download-{version}", "SPX.exe")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    shutil.copy2(src, path)
    with open(path, "ab") as f:            # make each version's file different
        f.write(version.encode())
    return path


def install_as(version, exe):
    spx.APP_VERSION = version
    sys.executable = exe
    spx.install()


orig_exe = sys.executable
try:
    print(f"Test folder: {T}\n")
    # an old SPX 2.0 install with logs, to check they are kept
    os.makedirs(os.path.join(spx.OLD_SPX_DIR, "logs"))
    open(os.path.join(spx.OLD_SPX_DIR, "logs", "clean_old.log"), "w").write("old log")
    open(os.path.join(spx.OLD_SPX_DIR, "SPX.exe"), "w").write("old exe")

    print("1. Fresh install")
    a = fake_download("2.1.0")
    install_as("2.1.0", a)
    check("program copied", os.path.isfile(spx.INSTALLED_EXE))
    check("Desktop shortcut", os.path.isfile(os.path.join(spx.DESKTOP, "SPX.lnk")))
    check("Start menu shortcut", os.path.isfile(os.path.join(spx.START_MENU, "SPX.lnk")))
    check("Apps list entry", reg_value("DisplayVersion") == "2.1.0", reg_value("DisplayVersion"))
    check("uninstall command points at installed exe",
          reg_value("UninstallString") == f'"{spx.INSTALLED_EXE}" --uninstall')
    check("old 2.0 folder removed, its logs kept",
          not os.path.exists(spx.OLD_SPX_DIR) and os.path.isfile(os.path.join(spx.LOG_DIR, "clean_old.log")))
    check("no weekly task created (it wasn't on)", not spx.task_exists())
    check("daily update check created", spx.task_exists(spx.UPDATE_TASK))

    print("\n2. Update 2.1.0 -> new version, with weekly auto-clean on")
    ok, msg = spx.set_auto_task(True)
    check("weekly task turned on", ok and spx.task_exists(), msg if not ok else "")
    open(os.path.join(spx.INSTALL_DIR, "settings.json"), "w").write('{"kept": true}')
    b = fake_download("9.9.9")
    install_as("9.9.9", b)
    with open(spx.INSTALLED_EXE, "rb") as f:
        check("new program file in place", f.read().endswith(b"9.9.9"))
    check("Apps list shows new version", reg_value("DisplayVersion") == "9.9.9", reg_value("DisplayVersion"))
    check("settings kept", os.path.isfile(os.path.join(spx.INSTALL_DIR, "settings.json")))
    check("weekly task still on", spx.task_exists())
    check("no leftover .new file", not os.path.exists(spx.INSTALLED_EXE + ".new"))

    print("\n3. Update while the installed SPX is running")
    running = subprocess.Popen([spx.INSTALLED_EXE, "-n", "30", "127.0.0.1"], stdout=subprocess.DEVNULL,
                               creationflags=spx.NO_WINDOW)
    time.sleep(1)
    c = fake_download("9.9.10")
    try:
        install_as("9.9.10", c)
        failed = None
    except OSError as e:
        failed = e
    with open(spx.INSTALLED_EXE, "rb") as f:
        tail = f.read()[-6:]
    check("update refused cleanly OR succeeded - never half-done",
          (failed is not None and tail.endswith(b"9.9.9")) or (failed is None and tail.endswith(b"9.9.10")),
          "refused: SPX says 'Installation failed' and the old version keeps working" if failed else "replaced")
    check("no leftover .new file", not os.path.exists(spx.INSTALLED_EXE + ".new"))
    running.kill()
    running.wait()

    print("\n4. Uninstall")
    spx.set_explorer_menu(True)
    sys.executable = orig_exe
    spx.uninstall(ask=False)
    check("program folder removed", not os.path.exists(spx.INSTALL_DIR))
    check("shortcuts removed", not os.listdir(spx.DESKTOP) and not os.listdir(spx.START_MENU))
    check("Apps list entry removed", reg_value("DisplayName") is None)
    check("weekly task removed", not spx.task_exists())
    check("update check removed", not spx.task_exists(spx.UPDATE_TASK))
    check("right-click menu removed", not spx.explorer_menu_on())
finally:
    sys.executable = orig_exe
    for cleanup in (lambda: winreg.DeleteKey(winreg.HKEY_CURRENT_USER, FAKE_KEY),
                    lambda: spx.set_auto_task(False) if spx.task_exists() else None,
                    lambda: spx.set_update_task(False) if spx.task_exists(spx.UPDATE_TASK) else None,
                    lambda: spx.set_explorer_menu(False),
                    lambda: shutil.rmtree(T, ignore_errors=True)):
        try:
            cleanup()
        except OSError:
            pass
    print(f"\nReal SPX untouched: folder {'present' if os.path.isdir(real['dir']) else 'absent'}, "
          f"entry key {real['key']}")
    print(f"\n{sum(results)} of {len(results)} checks passed")
    sys.exit(0 if all(results) else 1)
