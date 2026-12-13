"""Startup apps: the same on/off switch as Task Manager's Startup tab.

Part of SPX, moved out of spx.py. See spxlib/__init__.py for how names are shared."""
import os
import time
import winreg

import spx as S
from spx import _, j, known_folder, N_


# ------------------------------------------------------------- startup apps
# Uses the same on/off switch as Task Manager's Startup tab (Explorer\StartupApproved), so nothing is deleted
# and everything SPX turns off can be turned on again here or in Task Manager.
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_KEY_32 = r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"
STARTUP_KEEP = {"securityhealthsystray.exe": N_("Windows Security - keep it on"),
                "rtkauduservice64.exe": N_("Sound driver - keep it on"), "rthdvcpl.exe": N_("Sound driver - keep it on"),
                "igfxem.exe": N_("Graphics driver - keep it on"), "igfxtray.exe": N_("Graphics driver - keep it on"),
                "nvdisplay.container.exe": N_("Graphics driver - keep it on"), "ctfmon.exe": N_("Keyboard input - keep it on"),
                "synaptics": N_("Touchpad driver - keep it on"), "etdctrl.exe": N_("Touchpad driver - keep it on")}


def _startup_exe(command):
    c = os.path.expandvars(command.strip())
    if c.startswith('"'):
        c = c[1:].split('"', 1)[0]
    else:
        low = c.lower()
        i = low.find(".exe")
        c = c[:i + 4] if i >= 0 else c.split(" ", 1)[0]
    return os.path.basename(c).lower()


def _approved_state(hive, sub, name):
    try:
        with winreg.OpenKey(hive, APPROVED_KEY + "\\" + sub) as k:
            data, _x = winreg.QueryValueEx(k, name)
        return not (data and data[0] & 1)       # odd first byte = turned off
    except OSError:
        return True                             # no entry = on


def startup_items():
    """Programs that start with Windows: from the Run keys and the Startup folders."""
    items = []
    for hive, key, sub, where in ((winreg.HKEY_CURRENT_USER, RUN_KEY, "Run", "you"),
                                  (winreg.HKEY_LOCAL_MACHINE, RUN_KEY, "Run", "all users"),
                                  (winreg.HKEY_LOCAL_MACHINE, RUN_KEY_32, "Run32", "all users")):
        try:
            with winreg.OpenKey(hive, key) as k:
                i = 0
                while True:
                    try:
                        name, cmd, _x = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    i += 1
                    items.append({"name": name, "command": str(cmd), "exe": _startup_exe(str(cmd)), "hive": hive,
                                  "sub": sub, "value": name, "where": where})
        except OSError:
            pass
    for csidl, hive, where in ((0x07, winreg.HKEY_CURRENT_USER, "you"), (0x18, winreg.HKEY_LOCAL_MACHINE, "all users")):
        folder = known_folder(csidl)
        if not folder or not os.path.isdir(folder):
            continue
        for f in os.listdir(folder):
            if f.lower() == "desktop.ini":
                continue
            items.append({"name": os.path.splitext(f)[0], "command": j(folder, f), "exe": f.lower(), "hive": hive,
                          "sub": "StartupFolder", "value": f, "where": where})
    for it in items:
        it["enabled"] = _approved_state(it["hive"], it["sub"], it["value"])
        keep = next((_(v) for k, v in STARTUP_KEEP.items() if k in it["exe"] or k in it["name"].lower()), "")
        it["keep"] = bool(keep)
        it["note"] = keep or (_("Turn off to start Windows faster - you can still open it yourself")
                              if it["enabled"] else _("Turned off - it won't start with Windows"))
    items.sort(key=lambda x: (not x["enabled"], x["keep"], x["name"].lower()))
    return items


def set_startup(item, on):
    """Turn a startup program on/off the same way Task Manager does. Raises PermissionError without admin."""
    data = (b"\x02" + b"\x00" * 11) if on else (b"\x03\x00\x00\x00" + int(
        (time.time() + 11644473600) * 10_000_000).to_bytes(8, "little"))
    with winreg.CreateKeyEx(item["hive"], APPROVED_KEY + "\\" + item["sub"], 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, item["value"], 0, winreg.REG_BINARY, data)
    item["enabled"] = on
