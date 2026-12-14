# SPX Clean

**Free PC cleaner for Windows 10 and 11.** SPX shows what's filling your disk, cleans real junk, and tells you
what's safe to delete before you delete anything. No ads, no account, no "upgrade to Pro".

**Download:** [spxclean.com](https://spxclean.com) · **What it deletes:** [spxclean.com/what-spx-deletes](https://spxclean.com/what-spx-deletes)

SPX is open source. You can read every line that decides what gets deleted, build it yourself, and suggest
improvements.

## What it does
- **What's using my space**: every folder on any drive, sorted by size (list or treemap), each labelled
  *Safe to delete*, *Careful* or *Keep*, with a plain explanation.
- **Junk cleaner**: temp files, browser and app caches, crash reports, Windows Update leftovers. Files in use are skipped.
- **Programs**: uninstall one or several programs (including Microsoft Store apps), then remove the leftovers.
  Drivers and parts of Windows are marked *Keep*.
- **Big files & duplicates**, **remove old Windows (Windows.old)**, **RAM cleaner**, **startup programs**.
- **Weekly auto-clean** with your own rules (only when plugged in, folders SPX must never touch).
- **20 languages**: English, Română, Español, Português (Brasil), Français, Deutsch, Italiano, Nederlands, Polski,
  Русский, Українська, Türkçe, العربية, हिन्दी, Bahasa Indonesia, Tiếng Việt, 日本語, 한국어, 简体中文, 繁體中文.

## Safety rules
- The Windows folder, Program Files and ProgramData are protected. SPX only cleans a few known cache and temp folders there.
- Your own files go to the **Recycle Bin**, never straight to delete.
- Every deleted file is written to a log (SPX › About › log).
- The rules are in `spxlib/cleaning.py` (junk categories) and `spxlib/rules.py` (what each folder is).

## Privacy
Nothing is sent unless you say yes on first start. If you do, SPX sends only: a random install ID, the SPX and
Windows version, the event (installed, opened, cleaned...) and how many bytes were freed. It never sends names,
files, paths or your programs list. You can turn it off any time in About. The server setup is in `supabase/`,
so you can see exactly what is stored and who can read it.

## Run or build from source
Needs Windows 10/11 and Python 3.13.

```
pip install -r requirements.txt
python spx.py                 # run SPX
pyinstaller SPX.spec          # build dist\SPX\ (SPX.exe + _internal, one folder, no UPX)
python tools/make_setup.py    # build + wrap it in the installer: dist\SPX-Setup.exe (needs Inno Setup 6)
```

Command line: `SPX.exe --install`, `--uninstall`, `--auto` (weekly clean), `--check-update` (daily update check), `--portable` (run without installing).

Updates downloaded by SPX are checked against a signature (`spxlib/updater.py`, `spxlib/ed25519.py`). Only the
official releases are signed, so a build you make yourself won't auto-update to them.

## Translations
Texts live in `lang/<language>.json`. After changing texts in the code: `python tools/i18n_extract.py`, then
`python tools/check_translations.py` must say "all OK". Corrections from native speakers are very welcome.

## Contributing
Bug reports and suggestions: open an issue. For changes to what SPX deletes, please explain why the folder is
safe to clean. Being careful matters more here than cleaning more.

## Licence
[GPL-3.0](LICENSE). You may use, change and share SPX. Any copy you share must stay free and open under the same licence.

© 2026 Elvane Software
