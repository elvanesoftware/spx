"""Installed programs and Store apps: listing, Safe/Careful/Keep verdicts, last used, leftovers,
restore points and running uninstallers.

Part of SPX, moved out of spx.py. See spxlib/__init__.py for how names are shared."""
import ctypes
import datetime
import glob
import json
import os
import subprocess
import threading
import time
import winreg

import spx as S
from spx import _, DAY, HOME, j, LOCAL, N_, NO_WINDOW, norm, PROGFILES, PROGFILES86, PROGRAMDATA, REPARSE_POINT, ROAMING, SYSDRIVE, walk_files, WINDIR


# ---------------------------------------------------------- installed programs
UNINSTALL_PATH = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"


def installed_programs():
    found = {}
    sources = [(winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
               (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
               (winreg.HKEY_CURRENT_USER, 0)]
    for hive, view in sources:
        try:
            key = winreg.OpenKey(hive, UNINSTALL_PATH, 0, winreg.KEY_READ | view)
        except OSError:
            continue
        for i in range(winreg.QueryInfoKey(key)[0]):
            try:
                sub = winreg.OpenKey(key, winreg.EnumKey(key, i))
            except OSError:
                continue

            def val(name, default=None):
                try:
                    return winreg.QueryValueEx(sub, name)[0]
                except OSError:
                    return default
            name = val("DisplayName")
            if not name or val("SystemComponent", 0) == 1 or val("ParentKeyName") \
                    or val("ReleaseType") in ("Update", "Hotfix", "Security Update"):
                continue
            unins = val("UninstallString") or ""
            if not unins:
                continue
            size = (val("EstimatedSize", 0) or 0) * 1024
            date = str(val("InstallDate", "") or "")
            if len(date) == 8 and date.isdigit():
                date = f"{date[:4]}-{date[4:6]}-{date[6:]}"
            ident = (name.lower(), str(val("DisplayVersion", "")))
            if ident in found:
                continue
            found[ident] = {"name": name, "publisher": val("Publisher", "") or "",
                            "size": size, "date": date, "location": val("InstallLocation", "") or "",
                            "uninstall": unins, "version": val("DisplayVersion", "") or "",
                            "icon": str(val("DisplayIcon", "") or ""),
                            "reg": (hive, view, UNINSTALL_PATH + "\\" + winreg.EnumKey(key, i))}
    return sorted(found.values(), key=lambda x: -x["size"])


STORE_APPS_PS = r"""
$s=@{}; Get-StartApps | ForEach-Object { $f=$_.AppID.Split('!')[0]; if(-not $s.ContainsKey($f)){ $s[$f]=$_.Name } }
@(Get-AppxPackage | Where-Object { $_.SignatureKind -eq 'Store' -and -not $_.IsFramework -and -not $_.NonRemovable `
    -and $s.ContainsKey($_.PackageFamilyName) } | ForEach-Object {
  $d=''; try { $d=(Get-Item $_.InstallLocation -ErrorAction Stop).CreationTime.ToString('yyyy-MM-dd') } catch {}
  $p=$_.Publisher; try { $x=($_ | Get-AppxPackageManifest).Package.Properties.PublisherDisplayName
                         if($x -and $x -notlike 'ms-resource*'){ $p=$x } } catch {}
  [pscustomobject]@{ name=$s[$_.PackageFamilyName]; full=$_.PackageFullName; pub=$p;
                     ver=[string]$_.Version; loc=$_.InstallLocation; date=$d } }) | ConvertTo-Json -Compress
"""


def store_apps():
    """Microsoft Store apps the user can remove (system apps and frameworks are left out)."""
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", STORE_APPS_PS],
                           capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
        data = json.loads(r.stdout or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    if isinstance(data, dict):
        data = [data]
    out = []
    for a in data:
        pub = (a.get("pub") or "").split(",")[0].replace("CN=", "").strip()
        out.append({"name": a.get("name") or a.get("full"), "publisher": pub, "size": 0, "date": a.get("date") or "",
                    "location": a.get("loc") or "", "uninstall": "appx:" + a["full"], "version": a.get("ver") or "",
                    "icon": "", "appx": True})
    return out


def signature_info(path):
    """Who signed this file, checked by Windows: (signer or '', verified True/False/None)."""
    if not path or not os.path.isfile(path):
        return "", None
    ps = ("$s=Get-AuthenticodeSignature -LiteralPath $env:SPX_SIG; "
          "$n=''; if($s.SignerCertificate){ $n=$s.SignerCertificate.GetNameInfo('SimpleName',$false) }; "
          "Write-Output ($s.Status.ToString() + '|' + $n)")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                           text=True, timeout=20, creationflags=NO_WINDOW, env={**os.environ, "SPX_SIG": path})
        status, _x, signer = r.stdout.strip().partition("|")
    except (OSError, subprocess.SubprocessError):
        return "", None
    return signer.strip(), status == "Valid"


def is_leftover_entry(p):
    """The program is listed, but its uninstaller AND its folder are gone (deleted by hand)."""
    exe = uninstaller_exe(p.get("uninstall", ""))
    loc = (p.get("location") or "").strip().strip('"')
    if not exe or p.get("appx") or os.path.exists(exe):
        return False
    return not loc or not os.path.isdir(loc)


def remove_leftover_entry(p):
    """Back up the program's list entry to a .reg file, then remove the entry. Returns (ok, message)."""
    if not is_leftover_entry(p) or not p.get("reg"):
        return False, _("This program still looks installed, so SPX won't remove its entry.")
    hive, view, path = p["reg"]
    hive_name = "HKLM" if hive == winreg.HKEY_LOCAL_MACHINE else "HKCU"
    os.makedirs(S.LOG_DIR, exist_ok=True)
    backup = j(S.LOG_DIR, datetime.datetime.now().strftime("removed-entry_%Y-%m-%d_%H-%M-%S.reg"))
    flag = ["/reg:32"] if view == winreg.KEY_WOW64_32KEY else ["/reg:64"] if view else []
    r = subprocess.run(["reg", "export", f"{hive_name}\\{path}", backup, "/y", *flag], capture_output=True,
                       creationflags=NO_WINDOW)
    if r.returncode != 0 or not os.path.exists(backup):
        return False, _("SPX couldn't save a backup of the entry first, so nothing was changed.")
    try:
        winreg.DeleteKeyEx(hive, path, access=winreg.KEY_WOW64_64KEY if view == winreg.KEY_WOW64_64KEY
                           else winreg.KEY_WOW64_32KEY if view == winreg.KEY_WOW64_32KEY else 0)
    except PermissionError:
        return False, _("Windows needs administrator rights for this one. Use Deep clean mode and try again.")
    except OSError as e:
        return False, _("Windows didn't allow it ({x}).").format(x=e.strerror or e)
    return True, _("Removed. A backup was saved:\n{backup}\n\nDouble-click that file to put the entry back.").format(backup=backup)


def uninstaller_exe(cmd):
    cmd = (cmd or "").strip()
    if cmd.startswith('"'):
        return cmd[1:].partition('"')[0]
    if cmd.lower().startswith("msiexec") or cmd.startswith("appx:"):
        return ""
    idx = cmd.lower().find(".exe")
    return cmd[:idx + 4] if idx > 0 else ""


# ------------------------------------------------- is this program safe to uninstall?
# verdict: (label, colour)
PROG_VERDICTS = {
    "safe":    (N_("Safe to uninstall"), "#51cf66"),
    "careful": (N_("Careful"),           "#ffd43b"),
    "keep":    (N_("Keep"),              "#ff6b6b"),
    "self":    (N_("This app"),          "#4dabf7"),
}
SAFE_TEXT = N_("A normal app. Uninstalling it won't touch your own files (documents, photos, videos), "
             "and you can download it again anytime.")
HARDWARE_PUBLISHERS = ("intel", "realtek", "nvidia", "advanced micro devices", "amd ", "qualcomm", "mediatek",
                       "synaptics", "elan microelectronics", "dolby", "waves", "conexant", "cirrus logic",
                       "broadcom", "rivet networks", "killer")
SECURITY_WORDS = ("antivirus", "anti-virus", "norton", "mcafee", "avast", "avg ", "bitdefender", "kaspersky",
                  "eset", "malwarebytes", "total security", "internet security", "avira", "sophos", "trend micro")
# (words in the name, verdict, explanation) - first match wins
PROGRAM_RULES = [
    (("visual c++", "vc_redist", "vcredist"), "keep",
     N_("Shared building block that many programs and games need to start. Tiny - removing it saves almost "
     "nothing and can stop your apps from opening.")),
    ((".net", "dotnet", "desktop runtime", "windows app runtime", "windows app sdk"), "keep",
     N_("Shared building block (.NET) that many programs need. Removing it can stop them from opening.")),
    (("directx",), "keep", N_("Graphics building block games need.")),
    (("webview2",), "keep", N_("Windows part many apps use to show their windows. Windows reinstalls it anyway.")),
    (("microsoft edge",), "keep", N_("Part of Windows - Windows and other apps rely on it.")),
    (("pc manager", "hw osd", "vantage", "myasus", "armoury", "support assist", "command center",
      "hp system event", "control center"), "careful",
     N_("Tool from your PC's manufacturer. Usually safe, but special keys (volume, brightness, fan) or "
     "updates for your PC may stop working.")),
    (("update health tools", "application compatibility", "windows driver package", "driver",
      "chipset", "management engine", "serial io", "rapid storage", "bluetooth", "wi-fi", "wireless lan",
      "wlan", "ethernet", "touchpad", "thunderbolt", "dynamic platform", "innovation platform", "firmware",
      "audio", "graphics", "realtek", "apple mobile device"), "keep",
     N_("Driver or Windows component: it lets Windows talk to your hardware (sound, Wi-Fi, USB, chipset, "
     "screen...). Uninstalling it can make that hardware stop working.")),
    (SECURITY_WORDS, "careful",
     N_("Security software. If you remove it, make sure Windows Security (Defender) turns on afterwards.")),
    (("steam",), "careful",
     N_("⚠ Uninstalling Steam also deletes ALL your Steam games. To free space, uninstall single games "
     "inside Steam instead (right-click game → Manage → Uninstall).")),
    (("epic games launcher",), "careful",
     N_("Your Epic games need it to start. Uninstall single games inside the launcher instead.")),
    (("epic online services",), "careful",
     N_("Epic games and some other games need it to log in and play online. Remove it only if you have no "
     "Epic games.")),
    (("battle.net", "ea app", "origin", "ubisoft connect", "gog galaxy", "riot client", "riot vanguard",
      "xbox", "rockstar games launcher", "tlauncher"), "careful",
     N_("Game launcher - games installed through it may stop working or be removed with it.")),
    (("java", "openjdk", " jdk", " jre"), "careful",
     N_("Java. Some programs and games (for example Minecraft launchers) need it. Remove it only if "
     "nothing you use needs Java.")),
    (("python", "node.js", "git ", "visual studio", " sdk", "unity 20", "android studio", "xampp",
      "virtualbox", "vmware", "docker", "wsl"), "careful",
     N_("Programming / developer tool. If you code, or an app you use needs it, keep it. Projects and "
     "virtual machines that depend on it will stop working.")),
    (("gameinput", "openal", "physx", "vulkan", "asio", "redistributable", "runtime", "framework"), "careful",
     N_("Small shared part that some games or audio apps need. Not worth removing unless you know it's unused.")),
    (("onedrive",), "careful",
     N_("Syncs your files with the cloud. Your files stay online, but this PC stops syncing them.")),
    (("microsoft 365", "office", "teams meeting add-in"), "careful",
     N_("Microsoft Office (Word, Excel, Teams...). You need your Microsoft account to install it again.")),
    (("maintenance service",), "careful", N_("Keeps its main program updated. Remove it only with that program.")),
]


def classify_program(p):
    name, pub = p["name"].lower(), p["publisher"].lower()
    if name.startswith("spx"):
        return "self", _("This is SPX. To remove it, use the About tab → Uninstall SPX.")
    if p.get("appx"):
        if name in ("microsoft store", "microsoft defender", "windows security", "app installer", "terminal",
                    "windows terminal", "get help", "quick assist") or "defender" in name:
            return "keep", _("Part of Windows - you need it to install apps, stay protected or get help.")
        if any(h in f"{pub} " for h in HARDWARE_PUBLISHERS) or "nahimic" in name or any(
                w in name for w in ("intel", "nvidia", "amd ", "radeon", "realtek", "dolby", "dts", "synaptics",
                                    "thunderbolt", "audio console", "control center", "command center")):
            return "keep", _("Made by your hardware's manufacturer - it controls a driver or device in your PC.")
        if "microsoft" in pub:
            return "careful", (_("A Microsoft Store app that came with Windows. Remove it only if you never use it - "
                               "you can get it back free from the Microsoft Store."))
        return "safe", _("A Microsoft Store app. You can install it again from the Microsoft Store anytime.")
    if "steamapps" in p["location"].lower() or p["uninstall"].lower().startswith("steam://"):
        return "safe", (_("Steam game. Uninstalling goes through Steam, and you can download it again from "
                        "your Steam library anytime. Saves are usually kept in Steam Cloud."))
    for words, verdict, why in PROGRAM_RULES:
        if any(w in f" {name} " for w in words):
            return verdict, _(why)
    if any(h in f"{pub} " for h in HARDWARE_PUBLISHERS) and not any(
            w in name for w in ("experience", "nvidia app", "broadcast", "arc control")):
        return "keep", _("Made by your hardware's manufacturer - probably a driver your PC needs.")
    return "safe", _(SAFE_TEXT)


# ------------------------------------------------------------- last used
FILETIME_EPOCH = 116444736000000000


def last_used_map():
    """exe name -> last time it was started, from Windows' own records (no admin needed for UserAssist)."""
    import codecs
    import struct
    times = {}

    def add(exe, ts):
        exe = exe.lower()
        if ts > times.get(exe, 0):
            times[exe] = ts
    base = r"Software\Microsoft\Windows\CurrentVersion\Explorer\UserAssist"
    try:
        ua = winreg.OpenKey(winreg.HKEY_CURRENT_USER, base)
        for i in range(winreg.QueryInfoKey(ua)[0]):
            try:
                count = winreg.OpenKey(ua, winreg.EnumKey(ua, i) + r"\Count")
            except OSError:
                continue
            for k in range(winreg.QueryInfoKey(count)[1]):
                try:
                    vname, data, _x = winreg.EnumValue(count, k)
                except OSError:
                    continue
                path = codecs.decode(vname, "rot13")
                if isinstance(data, bytes) and len(data) >= 68 and path.lower().endswith(".exe"):
                    ft = struct.unpack_from("<Q", data, 60)[0]
                    if ft > FILETIME_EPOCH:
                        add(path.replace("/", "\\").split("\\")[-1], (ft - FILETIME_EPOCH) / 1e7)
    except OSError:
        pass
    for pf in glob.glob(j(WINDIR, "Prefetch", "*.pf")):      # readable with admin rights only
        try:
            add(os.path.basename(pf).rsplit("-", 1)[0], os.path.getmtime(pf))
        except OSError:
            pass
    return times


SKIP_EXE_WORDS = ("unins", "uninstall", "update", "crash", "helper", "setup", "install", "report", "elevat")


LEFTOVER_DENY = {"microsoft", "windows", "commonfiles", "packages", "temp", "programs", "nvidiacorporation", "intel",
                 "amd", "google", "mozilla", "apple", "adobe", "steam", "epicgames", "users", "default"}


def _plain_name(s):
    import re
    s = re.sub(r"\((x64|x86|64-bit|32-bit|64 bit|32 bit)\)|\b(x64|x86)\b", "", s.lower())
    s = re.sub(r"[\s\-_v]*\d+(\.\d+)+\s*$", "", s.strip())          # trailing version like "2.4.1"
    return "".join(c for c in s if c.isalnum())


def find_leftovers(p):
    """Folders a just-uninstalled program left behind: its install folder, and folders in AppData / ProgramData /
    Program Files named exactly like the program. Returns [(path, size)]."""
    if p.get("appx"):
        return []                      # Windows removes a Store app's data folder itself
    names = {_plain_name(p["name"])}
    loc = p.get("location", "").strip().strip('"')
    if loc:
        names.add(_plain_name(os.path.basename(loc.rstrip("\\"))))
    names = {n for n in names if len(n) >= 4 and n not in LEFTOVER_DENY}
    pub = _plain_name(p.get("publisher", ""))
    cands = set()
    if loc and os.path.isdir(loc):
        cands.add(loc)
    bases = [LOCAL, ROAMING, PROGRAMDATA, PROGFILES, PROGFILES86, j(HOME, "AppData", "LocalLow")]
    for base in bases:
        try:
            for e in os.scandir(base):
                if not e.is_dir(follow_symlinks=False):
                    continue
                n = _plain_name(e.name)
                if n in names:
                    cands.add(e.path)
                elif pub and n == pub and n not in LEFTOVER_DENY:      # Publisher\Program
                    for sub in os.scandir(e.path):
                        if sub.is_dir(follow_symlinks=False) and _plain_name(sub.name) in names:
                            cands.add(sub.path)
        except OSError:
            pass
    shared = {norm(x).rstrip("\\") for x in bases + [HOME, SYSDRIVE, WINDIR, j(LOCAL, "Programs")]}
    out = []
    for c in sorted(cands):
        nc = norm(c).rstrip("\\")
        try:
            link = os.path.islink(c) or getattr(os.lstat(c), "st_file_attributes", 0) & REPARSE_POINT
        except OSError:
            continue
        if nc in shared or link or S.is_protected(c) or S.is_core_folder(c) or norm(WINDIR) in nc:
            continue
        out.append((c, sum(s for _, s, _ in walk_files(c))))
    return out


def program_exes(p):
    exes, dirs = set(), set()
    icon = p.get("icon", "").split(",")[0].strip().strip('"')
    if icon.lower().endswith(".exe"):
        exes.add(os.path.basename(icon).lower())
        dirs.add(os.path.dirname(icon))
    loc = p["location"].strip().strip('"')
    if loc:
        dirs.add(loc)
    roots = {norm(PROGFILES), norm(PROGFILES86), norm(SYSDRIVE).rstrip("\\"), norm(WINDIR), norm(LOCAL)}
    for d in dirs:
        if not d or not os.path.isdir(d) or norm(d).rstrip("\\") in roots:
            continue
        try:
            for e in os.scandir(d):
                n = e.name.lower()
                if n.endswith(".exe") and not any(w in n for w in SKIP_EXE_WORDS):
                    exes.add(n)
        except OSError:
            pass
    return exes


def when_text(ts):
    if not ts:
        return "-"
    days = (time.time() - ts) / DAY
    if days < 1:
        return _("Today")
    if days < 2:
        return _("Yesterday")
    if days < 30:
        return _("{n} days ago").format(n=int(days))
    if days < 60:
        return _("1 month ago")
    if days < 365:
        return _("{n} months ago").format(n=int(days // 30))
    if days < 730:
        return _("1+ year ago")
    return _("{n}+ years ago").format(n=int(days // 365))


def create_restore_point(desc):
    """Windows restore point (needs admin; Windows allows about one per 24 h and skips extras). True if made."""
    if not S.is_admin():
        return False
    ps = ("Enable-ComputerRestore -Drive ($env:SystemDrive + '\\') -ErrorAction SilentlyContinue; "
          f"Checkpoint-Computer -Description '{desc[:60].replace(chr(39), '')}' -RestorePointType APPLICATION_UNINSTALL "
          "-WarningAction Stop -ErrorAction Stop")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                           timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def run_uninstaller(cmd, wait=False):
    """Start a program's own uninstaller. With wait=True, returns when it closes."""
    cmd = cmd.strip()
    if cmd.startswith("appx:"):        # Microsoft Store app: Windows removes it, no uninstaller window
        def go():
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            "Remove-AppxPackage -Package $env:SPX_PKG"], capture_output=True, timeout=600,
                           creationflags=NO_WINDOW, env={**os.environ, "SPX_PKG": cmd[5:]})
        if wait:
            try:
                go()
            except (OSError, subprocess.SubprocessError):
                return False
        else:
            threading.Thread(target=go, daemon=True).start()
        return True
    if cmd.startswith('"'):
        exe, _x, args = cmd[1:].partition('"')
    elif cmd.lower().startswith("msiexec"):
        exe, _x, args = cmd.partition(" ")
        args = args.replace("/I{", "/X{").replace("/i{", "/X{")  # some MSI entries say "install"
    else:
        idx = cmd.lower().find(".exe")
        exe, args = (cmd[:idx + 4], cmd[idx + 4:]) if idx > 0 else (cmd, "")
    info = S.SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x40
    info.lpVerb, info.lpFile = "open", exe.strip()
    info.lpParameters = args.strip() or None
    info.nShow = 1
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)):
        return False
    k32 = ctypes.windll.kernel32
    job = None
    if wait and info.hProcess:
        # many uninstallers copy themselves to Temp, start that copy and close at once:
        # a job object lets SPX wait for those helper processes too
        k32.CreateJobObjectW.restype = ctypes.c_void_p
        job = k32.CreateJobObjectW(None, None)
        if job and not k32.AssignProcessToJobObject(ctypes.c_void_p(job), info.hProcess):
            k32.CloseHandle(ctypes.c_void_p(job))
            job = None
        k32.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)
        buf = ctypes.create_string_buffer(48)    # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
        while job and k32.QueryInformationJobObject(ctypes.c_void_p(job), 1, buf, 48, None) \
                and int.from_bytes(buf.raw[40:44], "little") > 0:      # ActiveProcesses
            time.sleep(0.5)
    if job:
        k32.CloseHandle(ctypes.c_void_p(job))
    if info.hProcess:
        k32.CloseHandle(info.hProcess)
    return True
