"""Classification rules: what a folder or file is (System / Program / App data / Junk / Your files).

Part of SPX, moved out of spx.py. See spxlib/__init__.py for how names are shared."""
import os

import spx as S
from spx import _, j, LOCAL, N_, norm, PROGFILES, PROGFILES86, PROGRAMDATA, SYSDRIVE, WINDIR


# ---------------------------------------------------------- classification
# kind: (label, "can I delete it?", colour)
KINDS = {
    "system":  (N_("System"),       N_("No - Windows needs it"),        "#ff6b6b"),
    "program": (N_("Program"),      N_("Uninstall it instead"),         "#ffa94d"),
    "game":    (N_("Game"),         N_("Uninstall from its launcher"),  "#f783ac"),
    "appdata": (N_("App data"),     N_("Only if the app is gone"),      "#ffd43b"),
    "junk":    (N_("Junk / cache"), N_("Yes - safe to delete"),         "#51cf66"),
    "maybe":   (N_("Probably cache"), N_("Likely - to Recycle Bin"),    "#a9e34b"),
    "oldwin":  (N_("Old Windows"),  N_("Yes - with Disk Cleanup"),      "#63e6be"),
    "recycle": (N_("Recycle Bin"),  N_("Yes - empty it"),               "#51cf66"),
    "user":    (N_("Your files"),   N_("You decide"),                   "#4dabf7"),
    "unknown": (N_("Other"),        N_("Check what it is first"),       "#adb5bd"),
    "hidden":  (N_("Protected"),    N_("Use Deep clean mode to see"),   "#868e96"),
}
KIND_ORDER = ["system", "program", "game", "appdata", "user", "junk", "maybe", "oldwin", "recycle",
              "unknown", "hidden"]
OLD_WINDOWS_TEXT = N_(
    "This is NOT your current Windows - that one is C:\\Windows. Windows.old is a backup copy of your "
    "previous Windows, made during a big update so you can go back to it. Everything inside it (even "
    "System32) is part of that old copy. If your PC works fine, SPX can remove it for you - it first checks "
    "that none of your personal files are inside. After removing it you can no longer roll back to the old "
    "version. Windows also removes it by itself after about 10 days.")

OLD_WINDOWS_STORE_TEXT = N_(
    "This is NOT your current Windows - that one is C:\\Windows. Windows.old is a backup copy of your previous Windows, "
    "made during a big update so you can go back to it. If your PC works fine, you can remove it in Windows' storage "
    "settings: the button below opens them. Windows also removes it by itself after about 10 days.")
if S.STORE:                     # no administrator mode there, so nothing may point to Deep clean mode
    OLD_WINDOWS_TEXT = OLD_WINDOWS_STORE_TEXT
    KINDS["hidden"] = (KINDS["hidden"][0], N_("Only Windows can open it"), KINDS["hidden"][2])

JUNK_SEGMENTS = {"cache", "cache2", "code cache", "gpucache", "crashdumps", "inetcache", "d3dscache",
                 "dxcache", "glcache", "shadercache", "htmlcache", "cacheddata", "temp", "tmp",
                 "webcache", "dawncache", "grshadercache", "shadercache", "service worker"}
USER_DIRS = {"documents", "desktop", "pictures", "videos", "music", "downloads", "favorites",
             "contacts", "links", "saved games", "searches", "3d objects"}

_junk_roots = None


def junk_roots():
    global _junk_roots
    if _junk_roots is None:
        roots = []
        for c in S.make_categories(only_present=False):
            # history / cookies only pick a few named files inside a browser profile: the profile folder itself
            # (extensions, saved site data, settings) is not junk
            if c.key not in ("recycle", "wlogs") and not c.pick:
                roots += c.roots()
        _junk_roots = roots
    return _junk_roots


_bases = None
_junk_match = None


def _base_paths():
    """Windows' own folders, normalised once (classify runs for every folder of a drive)."""
    global _bases
    if _bases is None:
        _bases = (norm(WINDIR), norm(PROGFILES), norm(PROGFILES86), norm(PROGRAMDATA), norm(LOCAL),
                  norm(SYSDRIVE).rstrip("\\"))
    return _bases


def _is_junk_root(p):
    global _junk_match
    if _junk_match is None:
        roots = junk_roots()
        _junk_match = (frozenset(roots), tuple(r + "\\" for r in roots))
    exact, prefixes = _junk_match
    return p in exact or p.startswith(prefixes)


def classify(path, is_dir=True):
    """Return (kind, explanation) for a file or folder."""
    p = norm(path)
    base = os.path.basename(p)
    # path parts below the drive root, on any drive (C:, D:, USB...)
    parts = p[3:].split("\\") if len(p) > 3 and p[1:3] == ":\\" else []
    top = parts[0] if parts else ""
    other_drive = not p.startswith(_base_paths()[5])
    if other_drive and top in ("program files", "program files (x86)"):
        return "program", _("Installed programs on this drive. Remove them from the Programs tab, never by deleting files.")
    if other_drive and top == "steamlibrary" and len(parts) == 1:
        return "game", _("Your Steam games on this drive. Uninstall them from Steam to free space.")
    win, pf, pf86, pd, local, sysdrive = _base_paths()

    def under(root):
        return p == root or p.startswith(root + "\\")

    if not is_dir:
        if base == "pagefile.sys":
            return "system", _("Virtual memory. Windows manages its size automatically.")
        if base == "hiberfil.sys" and not S.STORE:       # (turning it off needs administrator rights)
            return "system", (_("Hibernation file. You can free it by turning hibernation off: "
                              "run 'powercfg /h off' in an admin terminal."))
        if base in ("hiberfil.sys", "swapfile.sys", "bootmgr", "dumpstack.log.tmp", "dumpstack.log"):
            return "system", _("Windows startup / memory file.")
        if base.startswith("ntuser."):
            return "system", _("Your Windows user profile settings.")
    if top == "$recycle.bin":
        return "recycle", _("Files you deleted earlier. Empty the Recycle Bin to free this space.")
    if top in ("windows.old", "$windows.~bt", "$windows.~ws"):
        if top == "windows.old":
            return "oldwin", _(OLD_WINDOWS_TEXT)
        return "system", _("Temporary files of a Windows update in progress. Disk Cleanup removes them when done.")
    if _is_junk_root(p):
        return "junk", _("Temporary or cache files. Apps and Windows rebuild them when needed.")
    if under(j(win, "temp")) or under(j(win, "softwaredistribution", "download")):
        if S.STORE:
            return "system", _("Temporary Windows files. You can clean them in Windows' storage settings.")
        return "junk", _("Temporary Windows files. Safe to delete (needs admin).")
    if under(j(win, "installer")):
        return "system", _("Windows Installer cache. Needed to repair or uninstall programs - don't delete.")
    if under(win) or top in ("system volume information", "recovery", "boot", "$winreagent",
                             "$windows.~bt", "$windows.~ws", "$sysreset", "perflogs", "msocache",
                             "config.msi", "intel", "amd", "nvidia"):
        if top == "system volume information":
            return "system", (_("System Restore points. You can shrink them in Windows: "
                              "System Properties → System Protection → Configure."))
        return "system", _("Part of Windows. Deleting it can break your PC.")
    if under(j(pd, "microsoft")):
        return "system", _("Windows data shared by all users.")
    if "steamapps" in parts:
        if "shadercache" in parts:
            return "junk", _("Steam shader cache. Rebuilt automatically when you play.")
        if "downloading" in parts or "temp" in parts:
            return "maybe", _("Unfinished Steam downloads. Safe if no download is running in Steam right now.")
        return "game", _("Steam game. Uninstall it from Steam (right-click the game → Manage → Uninstall).")
    if any(s in p for s in ("\\epic games\\", "\\riot games\\", "\\ea games\\", "\\ubisoft game launcher\\games",
                            "\\xboxgames\\", "\\gog galaxy\\games")) or top in ("xboxgames", "riot games"):
        return "game", _("Game. Uninstall it from its launcher or from the Programs tab.")
    if under(j(pf, "windowsapps")):
        return "program", _("Microsoft Store apps. Remove them in Windows Settings → Apps.")
    if under(pf) or under(pf86) or under(j(local, "programs")):
        return "program", _("Installed program. Remove it from the Programs tab, never by deleting files.")
    in_appdata = "appdata" in parts or under(pd)
    if in_appdata and JUNK_SEGMENTS.intersection(parts[1:]):
        # only guessed from the folder name - so it goes to the Recycle Bin, not deleted directly
        return "maybe", (_("Looks like an app's cache or temp folder (guessed from its name). Usually safe, "
                         "so SPX sends it to the Recycle Bin - you can restore it if the app misbehaves."))
    if under(pd):
        return "appdata", _("Data shared by programs. Delete only leftovers of programs you uninstalled.")
    if top == "users":
        if len(parts) < 2 or not parts[1]:
            return "user", _("Every user's personal files and app data. Double-click to see what's inside.")
        if parts[1] in ("public", "default", "default user", "all users"):
            return "system", _("Shared Windows user folder.")
        if len(parts) == 2:
            return "user", _("A user's personal folder.")
        if parts[2] == "appdata":
            if len(parts) > 4 and parts[3] == "local" and parts[4] == "packages":
                return "appdata", _("Data of Microsoft Store apps. Remove the app in Settings → Apps instead.")
            return "appdata", (_("Settings and data of your apps (saves, logins, chats). Delete only "
                               "leftovers of apps you've uninstalled."))
        if parts[2] == "downloads":
            return "user", _("Downloads. Old installers (.exe/.msi) and archives here are usually safe to delete.")
        if parts[2].startswith("onedrive"):
            return "user", _("OneDrive. Files here may also be in the cloud - deleting syncs everywhere.")
        if parts[2] in USER_DIRS:
            return "user", _("Your personal files. Only you know if you still need them.")
        if parts[2].startswith("."):
            return "appdata", _("Settings folder of a program or tool.")
        return "user", _("Inside your user folder. Probably yours - check before deleting.")
    if p.rstrip("\\") == sysdrive:
        return "system", _("Your main drive.")
    return "unknown", _("Not a standard Windows folder. Check what it is before deleting.")
