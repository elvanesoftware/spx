"""Installing and uninstalling SPX: shortcuts, uninstall entry, scheduled task, old versions.

Part of SPX, moved out of spx.py. See spxlib/__init__.py for how names are shared."""
import ctypes
import datetime
import glob
import os
import shutil
import subprocess
import sys
import winreg

import spx as S
from spx import _, APP_LONG, j, NO_WINDOW, norm, PUBLISHER, TEMP


# ------------------------------------------------------- install / uninstall
def _com_call(obj, index, restype, *args):
    """Call method number `index` of a COM interface pointer (ctypes, no extra modules)."""
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *[type(a) if hasattr(type(a), "from_param") else ctypes.c_void_p
                                                               for a in args])(vtbl[index])
    return fn(obj, *args)


def _guid(s):
    g = (ctypes.c_byte * 16)()
    ctypes.oledll.ole32.CLSIDFromString(ctypes.c_wchar_p(s), ctypes.byref(g))
    return g


def make_shortcut_native(lnk, target, icon):
    """Create a .lnk with Windows' own IShellLink, so no PowerShell window is needed."""
    ole = ctypes.oledll.ole32
    ctypes.windll.ole32.CoInitialize(None)
    link = ctypes.c_void_p()
    ole.CoCreateInstance(ctypes.byref(_guid("{00021401-0000-0000-C000-000000000046}")), None, 1,
                         ctypes.byref(_guid("{000214F9-0000-0000-C000-000000000046}")), ctypes.byref(link))
    W, HR = ctypes.c_wchar_p, ctypes.HRESULT
    try:
        _com_call(link, 20, HR, W(target))                          # SetPath
        _com_call(link, 9, HR, W(os.path.dirname(target)))          # SetWorkingDirectory
        _com_call(link, 7, HR, W(APP_LONG))                         # SetDescription
        _com_call(link, 17, HR, W(icon), ctypes.c_int(0))           # SetIconLocation
        pf = ctypes.c_void_p()
        _com_call(link, 0, HR, ctypes.byref(_guid("{0000010b-0000-0000-C000-000000000046}")),
                  ctypes.byref(pf))                                 # QueryInterface(IPersistFile)
        try:
            _com_call(pf, 6, HR, W(lnk), ctypes.c_int(1))           # Save
        finally:
            _com_call(pf, 2, ctypes.c_ulong)                        # Release
    finally:
        _com_call(link, 2, ctypes.c_ulong)


def make_shortcut(lnk, target, icon):
    try:
        make_shortcut_native(lnk, target, icon)
        if os.path.exists(lnk):
            return
    except Exception:
        pass
    q = lambda s: s.replace("'", "''")
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{q(lnk)}');"
          f"$s.TargetPath='{q(target)}';$s.WorkingDirectory='{q(os.path.dirname(target))}';"
          f"$s.IconLocation='{q(icon)},0';$s.Description='{q(APP_LONG)}';$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   capture_output=True, creationflags=NO_WINDOW)


def shortcut_paths():
    return [j(S.DESKTOP, "SPX.lnk"), j(S.START_MENU, "SPX.lnk")]


def remove_legacy():
    """Remove version 1 ('Junk Cleaner') if it is installed. Returns True if its weekly task was on."""
    had_task = S.task_exists(S.LEGACY_TASK)
    if had_task:
        subprocess.run(["schtasks", "/delete", "/f", "/tn", S.LEGACY_TASK], capture_output=True,
                       creationflags=NO_WINDOW)
    for lnk in (j(S.DESKTOP, "Junk Cleaner.lnk"), j(S.START_MENU, "Junk Cleaner.lnk")):
        try:
            os.remove(lnk)
        except OSError:
            pass
    shutil.rmtree(S.LEGACY_DIR, ignore_errors=True)
    # SPX 2.0 lived in %LOCALAPPDATA%\SPX: keep its logs, remove the rest
    if os.path.isdir(S.OLD_SPX_DIR) and norm(S.OLD_SPX_DIR) != norm(S.INSTALL_DIR):
        old_logs = j(S.OLD_SPX_DIR, "logs")
        if os.path.isdir(old_logs):
            os.makedirs(S.LOG_DIR, exist_ok=True)
            for name in os.listdir(old_logs):
                try:
                    shutil.move(j(old_logs, name), j(S.LOG_DIR, name))
                except OSError:
                    pass
        shutil.rmtree(S.OLD_SPX_DIR, ignore_errors=True)
    return had_task


def folder_size(path):
    total = 0
    for _p, size, _m in S.walk_files(path, skip_excluded=False):
        total += size
    return total


def install():
    os.makedirs(S.INSTALL_DIR, exist_ok=True)
    if S.ONEDIR and norm(sys.executable) != norm(S.INSTALLED_EXE):
        # one-folder build started from somewhere else (SPX-Setup.exe normally unpacks it straight into the
        # install folder, so this is only for a copied folder): copy SPX.exe + _internal over the installed copy
        try:
            shutil.copytree(os.path.dirname(sys.executable), S.INSTALL_DIR, dirs_exist_ok=True)
        except shutil.Error as e:
            raise PermissionError(str(e)) from e    # a file in use: the installed SPX is still open
    elif norm(sys.executable) != norm(S.INSTALLED_EXE):
        # copy next to it first, then swap in one step: if anything fails, the old SPX keeps working
        tmp = S.INSTALLED_EXE + ".new"
        try:
            shutil.copy2(sys.executable, tmp)
            os.replace(tmp, S.INSTALLED_EXE)
        except OSError:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise
    # shortcuts use the icon built into SPX.exe (the most reliable way for Explorer)
    icon = S.INSTALLED_EXE
    for old in glob.glob(j(S.INSTALL_DIR, "spx*.ico")):
        try:
            os.remove(old)
        except OSError:
            pass
    for lnk in shortcut_paths():
        try:
            os.remove(lnk)
        except OSError:
            pass
        make_shortcut(lnk, S.INSTALLED_EXE, icon)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, S.UNINSTALL_KEY) as k:
        for name, value in (("DisplayName", APP_LONG), ("DisplayVersion", S.APP_VERSION),
                            ("Publisher", PUBLISHER), ("DisplayIcon", icon),
                            ("InstallLocation", S.INSTALL_DIR),
                            ("UninstallString", f'"{S.INSTALLED_EXE}" --uninstall'),
                            ("QuietUninstallString", f'"{S.INSTALLED_EXE}" --uninstall --quiet'),  # winget
                            ("InstallDate", datetime.date.today().strftime("%Y%m%d"))):
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)
        winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD,
                          (folder_size(S.INSTALL_DIR) if S.ONEDIR else os.path.getsize(S.INSTALLED_EXE)) // 1024)
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)
    if remove_legacy() or S.task_exists():
        tr = subprocess.list2cmdline([S.INSTALLED_EXE, "--auto"])
        subprocess.run(["schtasks", "/create", "/f", "/tn", S.TASK_NAME, "/sc", "daily", "/st", "13:00",
                        "/tr", tr], capture_output=True, creationflags=NO_WINDOW)
    if not S.STORE:                 # daily check that tells the user about a new SPX (can be turned off in About)
        S.set_update_task(S.get_settings().get("update_notify", True) or bool(S.get_settings().get("auto_update")))
    # make Explorer pick up the new icon
    subprocess.run(["ie4uinit.exe", "-show"], capture_output=True, creationflags=NO_WINDOW)


def remove_install_dir():
    """Remove SPX's folder. A running exe (and the files it has open) can't be deleted, but Windows lets them be
    moved: move them to the temp folder (cleaned like any other temp file) and delete the rest. Anything still
    left is removed by a hidden command a few seconds after SPX has closed."""
    if norm(os.path.dirname(sys.executable)) == norm(S.INSTALL_DIR):
        park = TEMP or os.path.dirname(S.INSTALL_DIR)
        moves = [(sys.executable, j(park, f"SPX-removed-{os.getpid()}.exe"))]
        if S.ONEDIR:
            moves.append((j(S.INSTALL_DIR, "_internal"), j(park, f"SPX-removed-{os.getpid()}-files")))
        for src, dst in moves:
            try:
                os.replace(src, dst)
            except OSError:
                pass
    shutil.rmtree(S.INSTALL_DIR, ignore_errors=True)
    if os.path.isdir(S.INSTALL_DIR):
        try:
            subprocess.Popen(f'cmd /c ping -n 5 127.0.0.1 >nul & rmdir /s /q "{S.INSTALL_DIR}"',
                             creationflags=NO_WINDOW | 0x00000200)      # new process group: outlives SPX, no console window
        except OSError:
            pass


def uninstall(ask=True):
    if ask:
        if ctypes.windll.user32.MessageBoxW(None, _("Remove SPX from this PC?\n\nYour files are not affected."),
                                            _("Uninstall SPX"), 0x04 | 0x20) != 6:
            return
    S.report("uninstall_spx", wait=True)
    if S.task_exists():
        S.set_auto_task(False)
    if S.task_exists(S.UPDATE_TASK):
        S.set_update_task(False)
    S.set_explorer_menu(False)
    for lnk in shortcut_paths():
        try:
            os.remove(lnk)
        except OSError:
            pass
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, S.UNINSTALL_KEY)
    except OSError:
        pass
    remove_install_dir()
    if ask:
        ctypes.windll.user32.MessageBoxW(None, _("SPX has been removed."), _("Uninstall SPX"), 0x40)


def offer_install():
    """Called when SPX.exe is started from outside its install folder. Returns True to keep running here."""
    updating = os.path.exists(S.INSTALLED_EXE)
    text = (_("Update the installed SPX to this version?") if updating else
            _("Install SPX on this PC?\n\nThis adds SPX to your Start menu and Desktop.\n"
            "Choose 'No' to just run it once without installing."))
    answer = ctypes.windll.user32.MessageBoxW(None, text, APP_LONG, 0x03 | 0x20)  # Yes/No/Cancel
    if answer == 2:      # cancel
        sys.exit(0)
    if answer == 7:      # no -> run portable
        return True
    while True:
        try:
            install()
            break
        except PermissionError:
            # the installed SPX is open (Windows won't replace a running program)
            if ctypes.windll.user32.MessageBoxW(
                    None, _("SPX is still open, so it can't be updated yet.\n\nClose the SPX window "
                          "(also check the taskbar), then press Retry."), APP_LONG, 0x05 | 0x30) != 4:  # Retry
                return True
        except Exception as e:
            ctypes.windll.user32.MessageBoxW(None, _("Installation failed:\n{e}").format(e=e), APP_LONG, 0x10)
            return True
    subprocess.Popen([S.INSTALLED_EXE])
    sys.exit(0)
