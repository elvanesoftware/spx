"""App updates: which installed apps have a newer version (Windows' own updater, winget) and updating them.

Part of SPX. See spxlib/__init__.py for how names are shared. Nothing here sends anything to Elvane's servers:
winget talks only to Microsoft's app catalog and the app makers' download sites."""
import os
import re
import shutil
import subprocess

import spx as S
from spx import _, LOCAL, N_, NO_WINDOW


class WingetMissing(Exception):
    """This PC has no winget (App Installer from the Microsoft Store)."""


WINGET_STORE_LINK = "ms-windows-store://pdp/?ProductId=9NBLGGH4NNS1"   # App Installer
SOURCES = ("winget", "msstore")
SELF_IDS = {"elvanesoftware.spxclean"}                                 # SPX updates itself

# Apps whose first version number goes up every few weeks: a "big" number jump is normal for them.
RAPID_IDS = ("mozilla.firefox", "mozilla.thunderbird", "google.chrome", "microsoft.edge", "brave.brave",
             "opera.opera", "vivaldi.vivaldi", "discord.discord", "slacktechnologies.slack", "zoom.zoom",
             "spotify.spotify", "microsoft.teams", "valve.steam", "microsoft.outlook", "microsoft.onedrive",
             "notepad++.notepad++", "7zip.7zip", "telegram.telegramdesktop", "whatsapp.whatsapp", "obsidian.obsidian")
# Updates that can break someone's projects or virtual machines: always "check before updating".
CAREFUL_IDS = ("unity.unity.", "oracle.virtualbox", "microsoft.visualstudio.", "docker.dockerdesktop",
               "vmware.", "blender.blender")
# Pieces other programs need: fine to update, but nobody recognises them, so they start unticked.
SYSTEM_IDS = ("microsoft.vcredist", "microsoft.dotnet", "microsoft.windowsappruntime", "microsoft.windowsappsdk",
              "microsoft.windowssdk", "microsoft.ui.xaml", "microsoft.directx", "microsoft.vclibs",
              "microsoft.appinstaller", "microsoft.edgewebview2runtime")

# winget exit codes (github.com/microsoft/winget-cli doc/windows/package-manager/winget/returnCodes.md)
REASONS = {
    0x8A150101: N_("The app is open. Close it and try again."),
    0x8A150103: N_("A file of the app is in use. Close the app and try again."),
    0x8A150102: N_("Another install is running. Try again when it has finished."),
    0x8A150105: N_("The disk is full."),
    0x8A150107: N_("No internet connection."),
    0x8A150109: N_("Updated - restart the PC to finish."),
    0x8A15010A: N_("Restart the PC first, then try again."),
    0x8A15010C: N_("Cancelled."),
    0x8A15010F: N_("Blocked by your organisation's policy."),
    0x8A150011: N_("The download didn't match what was expected, so it wasn't installed (safety check)."),
    0x8A15002B: N_("No update for this app on this PC (it may need the app maker's own updater)."),
    0x8A150044: N_("The app maker's terms must be accepted - update it from the app itself."),
    0x8A150056: N_("Needs administrator permission, which was refused."),
}
DONE_NEEDS_RESTART = 0x8A150109


def winget_path():
    found = shutil.which("winget")
    if found:
        return found
    alias = os.path.join(LOCAL, "Microsoft", "WindowsApps", "winget.exe")
    return alias if os.path.lexists(alias) else None


def _run_winget(args, timeout):
    exe = S.winget_path()
    if not exe:
        raise WingetMissing()
    r = subprocess.run([exe, *args], capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    out = (r.stdout or b"") + b"\n" + (r.stderr or b"")
    return r.returncode & 0xFFFFFFFF, out.decode("utf-8", errors="replace")


def _lines(text):
    """Output lines as they look on screen: the spinner (\\r redraws) and progress bars removed."""
    out = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.split("\r")[-1].rstrip()
        if line.strip() and line.strip() not in ("-", "\\", "|", "/") and not any(c in line for c in "█▒"):
            out.append(line)
    return out


def parse_upgrade_table(text):
    """Rows of `winget upgrade`. Read from the right (source, new version, installed version, id) so it
    works whatever the Windows language is; the name is what's left."""
    rows = []
    for line in _lines(text):
        spans = [m.span() for m in re.finditer(r"\S+", line)]
        parts = [line[a:b] for a, b in spans]
        if len(parts) < 5 or parts[-1].lower() not in SOURCES or set(line.strip()) == {"-"}:
            continue
        source, available = parts[-1], parts[-2]
        k = len(parts) - 3
        version = parts[k]
        if k - 1 >= 0 and parts[k - 1] in ("<", ">"):
            k -= 1
            version = parts[k] + " " + version
        if k < 2:
            continue
        pkg_id = parts[k - 1]
        name = line[:spans[k - 1][0]].strip()
        rows.append({"name": name, "id": pkg_id, "version": version, "available": available, "source": source})
    return rows


def _major(v):
    for tok in str(v).replace("<", " ").replace(">", " ").split():
        digits = tok.split(".")[0]
        if digits.isdigit():
            return int(digits)
    return None


def classify_update(u):
    """'system' (other programs need it), 'major' (check before updating) or 'ok'."""
    pid = u["id"].lower()
    if pid.startswith(SYSTEM_IDS):
        return "system"
    if pid.startswith(CAREFUL_IDS):
        return "major"
    if pid.startswith(RAPID_IDS):
        return "ok"
    a, b = _major(u["version"]), _major(u["available"])
    return "major" if a is not None and b is not None and a != b else "ok"


def list_updates(timeout=180):
    """Apps on this PC that winget can update, each with 'kind' (see classify_update). SPX itself is left out.
    Raises WingetMissing, or RuntimeError with winget's message if the check failed."""
    code, out = _run_winget(["upgrade", "--accept-source-agreements", "--disable-interactivity"], timeout)
    rows = [r for r in parse_upgrade_table(out) if r["id"].lower() not in SELF_IDS]
    if not rows and code != 0:
        lines = _lines(out)
        raise RuntimeError(lines[-1] if lines else _("winget stopped with code {code}").format(code=hex(code)))
    seen, result = set(), []
    for r in rows:
        if r["id"] not in seen:
            seen.add(r["id"])
            r["kind"] = classify_update(r)
            result.append(r)
    return result


def update_app(pkg_id, timeout=1800):
    """Update one app silently. Returns (ok, exit code, winget's last line)."""
    try:
        code, out = _run_winget(["upgrade", "--id", pkg_id, "--exact", "--silent", "--accept-package-agreements",
                                 "--accept-source-agreements", "--disable-interactivity"], timeout)
    except subprocess.TimeoutExpired:
        return False, -1, _("It took too long and was stopped.")
    lines = _lines(out)
    return code in (0, DONE_NEEDS_RESTART), code, (lines[-1].strip() if lines else "")


def failure_reason(code, last_line):
    """A plain reason for a failed update, in the user's language."""
    text = REASONS.get(code & 0xFFFFFFFF) if isinstance(code, int) else None
    if text:
        return _(text)
    return last_line or _("Something went wrong (code {code}).").format(code=hex(code & 0xFFFFFFFF))


def running_exes():
    try:
        r = subprocess.run(["tasklist", "/fo", "csv", "/nh"], capture_output=True, timeout=20,
                           creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return set()
    return {line.split('","')[0].strip('"').lower()
            for line in r.stdout.decode("mbcs", errors="replace").splitlines() if line.startswith('"')}


def _program_for(update, programs):
    name = update["name"].lower()
    prefix = name[:-1] if name.endswith("…") else None
    for p in programs:
        pn = p["name"].lower()
        if pn == name or (prefix and pn.startswith(prefix)):
            return p
    return None


def running_apps(updates, programs):
    """Names of the apps in `updates` that are running now (matched to installed programs by name)."""
    running = S.running_exes()
    names = []
    for u in updates:
        p = _program_for(u, programs)
        if p and S.program_exes(p) & running:
            names.append(u["name"])
    return names
