"""Open SPX off-screen in each language, screenshot every tab and report text that doesn't fit.

    py tools\\i18n_gui_test.py <out_folder> [codes...] [--shots=en,de,ar] [--light]

Nothing on this PC is touched: settings/stats/scan history go to a scratch folder, no stats are sent, message boxes
are answered automatically, and the Programs / RAM / Startup tabs show a made-up demo list instead of this PC's own
programs. Exit code 1 if any language has text that is cut off.
"""
import json, os, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

DEMO_PROGRAMS = [("Google Chrome", "Google LLC", 612), ("Steam", "Valve Corporation", 488),
                 ("Microsoft Visual C++ 2015-2022 Redistributable (x64)", "Microsoft Corporation", 20),
                 ("Spotify", "Spotify AB", 402), ("Realtek Audio Driver", "Realtek Semiconductor Corp.", 85),
                 ("Discord", "Discord Inc.", 390), ("Python 3.13.1 (64-bit)", "Python Software Foundation", 110),
                 ("7-Zip 24.08 (x64)", "Igor Pavlov", 6), ("NVIDIA Graphics Driver", "NVIDIA Corporation", 1200),
                 ("Epic Games Launcher", "Epic Games, Inc.", 230)]
DEMO_RAM = [("chrome.exe", 23, 1890), ("svchost.exe", 71, 702), ("discord.exe", 6, 611), ("spotify.exe", 5, 318),
            ("explorer.exe", 1, 164), ("onedrive.exe", 1, 121), ("spx.exe", 1, 41)]
DEMO_STARTUP = [("Discord", "discord.exe", True, "you"), ("Steam", "steam.exe", True, "you"),
                ("Spotify", "spotify.exe", False, "you"), ("Adobe Updater", "adobeupdater.exe", False, "all users"),
                ("Windows Security notification icon", "securityhealthsystray.exe", True, "all users"),
                ("Realtek Audio", "rtkauduservice64.exe", True, "all users")]


def grab(hwnd, out):
    import ctypes
    from ctypes import wintypes
    from PIL import Image
    u, gdi = ctypes.windll.user32, ctypes.windll.gdi32
    r = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    dc = u.GetWindowDC(hwnd)
    mdc = gdi.CreateCompatibleDC(dc)
    bmp = gdi.CreateCompatibleBitmap(dc, w, h)
    gdi.SelectObject(mdc, bmp)
    u.PrintWindow(hwnd, mdc, 2)

    class BIH(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("a", wintypes.LONG), ("b", wintypes.LONG),
                    ("c", wintypes.DWORD), ("d", wintypes.DWORD)]
    bi = BIH(ctypes.sizeof(BIH), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * h * 4)
    gdi.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB").save(out)
    gdi.DeleteObject(bmp)
    gdi.DeleteDC(mdc)
    u.ReleaseDC(hwnd, dc)


def child(code, out, shots, light, picker):
    import tkinter as tk
    from tkinter import font as tkfont
    import spx
    scratch = tempfile.mkdtemp(prefix="spx_i18n_")
    spx.SETTINGS_FILE, spx.STATS_FILE, spx.SCANS_FILE, spx.SPACE_FILE = (
        os.path.join(scratch, n) for n in ("settings.json", "stats.json", "scans.json", "space.json"))
    # made-up Space history (never this PC's own folders), and no real measuring of the drive
    import datetime
    gb = 1024 ** 3
    demo_root = os.path.join(spx.SYSDRIVE, "Users", "Demo")

    def demo_folders(k):
        return {os.path.join(demo_root, "Documents", "Game", "builds"): (1.5 + 0.9 * k) * gb,
                os.path.join(demo_root, "Documents", "Game"): (1.9 + 0.9 * k) * gb,
                os.path.join(demo_root, "Documents"): (4 + 0.9 * k) * gb,
                os.path.join(demo_root, "Videos", "Captures"): (6 - 0.4 * k) * gb,
                os.path.join(demo_root, "AppData", "Local", "Temp"): 0.8 * gb}
    days = [{"date": (datetime.date.today() - datetime.timedelta(days=6 - k)).isoformat(), "time": time.time(),
             "free": (20 - 1.9 * k) * gb, "used": 100 * gb, "total": 120 * gb, "folders": demo_folders(k)}
            for k in range(7)]
    json.dump({"days": days}, open(spx.SPACE_FILE, "w"))
    spx.record_space = lambda sizes=None: None
    spx.take_snapshot = lambda progress=None: {}
    spx.recent_changes = lambda hours=48, progress=None: [(os.path.join(demo_root, "Documents", "Game", "builds"),
                                                           5.4 * gb)]
    settings = {"language": code, "welcomed": True, "telemetry": False, "theme": "light" if light else "dark"}
    if picker:
        settings = {"telemetry": False}
    json.dump(settings, open(spx.SETTINGS_FILE, "w"))
    json.dump({"first_use": time.time() - 60 * 86400, "bytes_freed": 19.9 * 1024 ** 3, "cleans": 17, "opens": 45,
               "files_deleted": 63120, "auto_cleans": 6, "programs_uninstalled": 5, "biggest_clean": 8.9 * 1024 ** 3,
               "old_windows_freed": 8.6 * 1024 ** 3, "recycled_bytes": 2.0 * 1024 ** 3, "ram_cleans": 9,
               "ram_freed": 3.4 * 1024 ** 3} if not picker else {"opens": 1}, open(spx.STATS_FILE, "w"))
    spx.report = lambda *a, **k: None
    spx.task_exists = lambda name=None: False
    spx.drive_health = lambda d: ("Healthy", "SSD", "Demo SSD")
    if picker:
        spx.windows_language = lambda: code

    def demo_programs():
        return [{"name": n, "publisher": pub, "size": mb * 1024 ** 2, "date": "2026-03-14", "location": "",
                 "uninstall": "", "version": "1.0", "icon": ""} for n, pub, mb in DEMO_PROGRAMS]
    spx.installed_programs = demo_programs
    spx.store_apps = lambda: []
    spx.last_used_map = lambda: {"chrome.exe": time.time() - 3 * 86400}
    spx.signature_info = lambda p: ("", None)

    def demo_updates():                   # Programs -> App updates: a made-up list, winget is never run
        rows = [("Mozilla Firefox (x64 en-US)", "Mozilla.Firefox", "134.0.1", "162.0"),
                ("OBS Studio", "OBSProject.OBSStudio", "30.0.2", "33.0.3"),
                ("Microsoft Visual C++ v14 Redistributable (x64) - 14.50.35719", "Microsoft.VCRedist.2015+.x64",
                 "14.50.35719.0", "14.52.37029.0")]
        out = [{"name": n, "id": i, "version": v, "available": av, "source": "winget"} for n, i, v, av in rows]
        for u in out:
            u["kind"] = spx.classify_update(u)
        return out
    spx.list_updates = demo_updates

    def demo_ram():
        rows = []
        for exe, n, mb in DEMO_RAM:
            name, kind, note = spx.describe_process(exe)
            rows.append({"exe": exe, "count": n, "ram": mb * 1024 ** 2, "name": name, "kind": kind, "note": note})
        return rows
    spx.ram_processes = demo_ram

    def demo_startup():
        rows = []
        for name, exe, on, where in DEMO_STARTUP:
            keep = spx._(spx.STARTUP_KEEP[exe]) if exe in spx.STARTUP_KEEP else ""
            rows.append({"name": name, "exe": exe, "enabled": on, "where": where, "keep": bool(keep),
                         "note": keep or (spx._("Turn off to start Windows faster - you can still open it yourself")
                                          if on else spx._("Turned off - it won't start with Windows"))})
        return rows
    spx.startup_items = demo_startup

    answers = []
    from tkinter import messagebox

    def box(kind):
        def f(title=None, message=None, **k):
            answers.append((kind, title, message))
            return False if kind.startswith("ask") else "ok"
        return f
    for kind in ("showinfo", "showwarning", "showerror", "askyesno", "askyesnocancel"):
        setattr(messagebox, kind, box(kind))

    orig_geom = spx.start_geometry
    def hidden_geometry(root, *a):      # on the screen but fully transparent: nothing shows, Windows still draws it
        root.attributes("-alpha", 0.0)
        return orig_geom(root, *a)
    spx.start_geometry = hidden_geometry
    orig_top = tk.Toplevel.__init__

    def hidden_toplevel(self, *a, **k):
        orig_top(self, *a, **k)
        self.attributes("-alpha", 0.0)
    tk.Toplevel.__init__ = hidden_toplevel

    problems = []

    def walk(w):
        yield w
        for c in w.winfo_children():
            yield from walk(c)

    def settle(root, secs):
        end = time.time() + secs
        while time.time() < end:
            root.update()
            time.sleep(0.02)

    def ttk_style_font(w):
        from tkinter import ttk
        return ttk.Style().lookup("TNotebook.Tab", "font") or "TkDefaultFont"

    def check_fit(root, where):
        for w in walk(root):
            try:
                cls = w.winfo_class()
                if not w.winfo_ismapped():
                    continue
                if cls in ("TLabel", "TButton", "TCheckbutton") and str(w.cget("text")).strip():
                    if w.winfo_reqwidth() > w.winfo_width() + 2:
                        problems.append(f"{where}: cut off ({w.winfo_reqwidth()} > {w.winfo_width()}px): "
                                        f"{str(w.cget('text'))[:70]!r}")
                    parent = w.nametowidget(w.winfo_parent())
                    if w.winfo_x() + w.winfo_width() > parent.winfo_width() + 2 or w.winfo_x() < -2:
                        problems.append(f"{where}: sticks out of its box: {str(w.cget('text'))[:70]!r}")
                if cls == "Treeview":
                    f = tkfont.nametofont("TkHeadingFont")
                    for col in w["columns"]:
                        text = w.heading(col, "text")
                        if text and f.measure(text) + 16 > int(w.column(col, "width")):
                            problems.append(f"{where}: column heading cut off: {text!r}")
                if cls == "TNotebook" and where == "tab 1":
                    # Tk's own measure of the tab row alone: more than the room it has = names are cut off
                    need = spx.tab_row_width(w, [w.tab(t, "text") for t in w.tabs()])
                    if need > w.winfo_width():
                        problems.append(f"{where}: tab names cut off (they need {need} px, have "
                                        f"{w.winfo_width()} px): " + " | ".join(w.tab(t, "text").strip()
                                                                               for t in w.tabs()))
                if cls == "TNotebook" and where == "tab 1":
                    f = tkfont.nametofont(ttk_style_font(w))
                    hits = {}
                    for x in range(0, w.winfo_width()):
                        i = w.tk.call(w, "identify", "tab", x, 12)
                        if i != "":
                            hits[int(i)] = hits.get(int(i), 0) + 1
                    for i, t in enumerate(w.tabs()):
                        text = w.tab(t, "text").strip()
                        # tab icons (emoji) are drawn wider than Tk measures them, plus the tab's own padding
                        extra = 42 if spx.is_icon(text.split(" ", 1)[0]) else 26
                        if hits.get(i, 0) < f.measure(text) + extra:
                            problems.append(f"{where}: tab name cut off: {text!r}")
            except tk.TclError:
                pass

    def mainloop(self, n=0):
        settle(self, 1.0)
        nb = next(w for w in walk(self) if w.winfo_class() == "TNotebook")
        tabs = nb.tabs()
        for i, t in enumerate(tabs):
            nb.select(t)
            settle(self, 1.2 if i == 0 else 0.8)
            check_fit(self, f"tab {i + 1}")
            if shots:
                grab(int(self.wm_frame(), 16), os.path.join(out, f"{code}_{i + 1}.png"))
        # Programs -> App updates (not in the Store build)
        sw = next((w for w in walk(self) if w.winfo_class() == "TButton"
                   and str(w.cget("text")) == spx._("🔄  App updates")), None)
        if sw is not None:
            nb.select(next(t for t in tabs if str(sw).startswith(t + ".")))
            sw.invoke()
            settle(self, 1.5)
            check_fit(self, "app updates")
            if shots:
                grab(int(self.wm_frame(), 16), os.path.join(out, f"{code}_appupdates.png"))
        elif not spx.STORE:
            problems.append("app updates: the switch button is missing")
        # the auto-clean settings window
        gear = next(w for w in walk(self) if w.winfo_class() == "TButton" and str(w.cget("text")) == "⚙")
        nb.select(next(t for t in tabs if str(gear).startswith(t + ".")))     # the Junk cleaner tab
        settle(self, 0.3)
        gear.invoke()
        settle(self, 0.6)
        win = next(w for w in self.winfo_children() if w.winfo_class() == "Toplevel")
        settle(self, 0.6)
        check_fit(win, "auto-clean settings")
        if shots:
            grab(int(win.wm_frame(), 16), os.path.join(out, f"{code}_autoclean.png"))
        win.destroy()
        # the Space history tab, opened with the Home button
        nb.select(tabs[0])
        settle(self, 0.3)
        hist_btn = next(w for w in walk(self) if w.winfo_class() == "TButton"
                        and str(w.cget("text")) == spx._("📈  Where did my space go?"))
        hist_btn.invoke()
        settle(self, 1.5)
        win = next((w for w in self.winfo_children() if w.winfo_class() == "Toplevel"), None)
        if win is None:
            problems.append("space history: the Home button did not open it")
        else:
            check_fit(win, "space history")
            rows = [c for w in walk(win) if w.winfo_class() == "Treeview" for c in w.get_children()]
            if not rows:
                problems.append("space history: the list is empty")
            if shots:
                grab(int(win.wm_frame(), 16), os.path.join(out, f"{code}_history.png"))
            win.destroy()
        self.destroy()

    tk.Tk.mainloop = mainloop
    if picker:     # screenshot the first-start language window, then press Continue
        orig_wait = tk.Misc.wait_window

        def wait_window(self, window=None):
            settle(self, 0.8)
            check_fit(window, "language picker")
            grab(int(window.wm_frame(), 16), os.path.join(out, f"{code}_picker.png"))
            window.destroy()
        tk.Misc.wait_window = wait_window
    if picker and os.path.exists(os.path.join(out, f"{code}_picker.png")):
        os.remove(os.path.join(out, f"{code}_picker.png"))
    try:
        spx.run_gui()
        if picker and not os.path.exists(os.path.join(out, f"{code}_picker.png")):
            problems.append("the first-start language window did not open")
    except Exception:
        import traceback
        problems.append("CRASH: " + traceback.format_exc())
    print(json.dumps({"code": code, "problems": problems, "messages": len(answers)}))


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = os.path.abspath(args[0])
    os.makedirs(out, exist_ok=True)
    import spx
    codes = args[1:] or [c for c, _n in spx.LANGUAGES]
    shots = next((a[8:].split(",") for a in sys.argv if a.startswith("--shots=")), codes)
    bad = 0
    for code in codes:
        cmd = [sys.executable, os.path.abspath(__file__), "--child", code, out, "1" if code in shots else "0",
               "1" if "--light" in sys.argv else "0", "1" if "--picker" in sys.argv else "0"]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=180)
        line = (r.stdout.strip().splitlines() or [""])[-1]
        try:
            res = json.loads(line)
        except ValueError:
            res = {"code": code, "problems": ["no result: " + (r.stderr or r.stdout)[-800:]]}
        bad += bool(res["problems"])
        print(f"{code:6} " + ("OK" if not res["problems"] else f"{len(res['problems'])} problem(s)"))
        for p in res["problems"][:25]:
            print("       " + p)
    print(f"\n{len(codes) - bad} of {len(codes)} languages OK")
    return 1 if bad else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        c, o, s, l, p = sys.argv[2:7]
        child(c, o, s == "1", l == "1", p == "1")
    else:
        sys.exit(main())
