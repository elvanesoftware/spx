# SPX installer

`spx.iss` is the Inno Setup 6 script that turns the PyInstaller one-folder build (`dist\SPX\`) into
`dist\SPX-Setup.exe`. Build both with:

```
py tools\make_setup.py            # PyInstaller (SPX.spec) + Inno Setup
py tools\make_setup.py --no-build # only the installer, from the existing dist\SPX\
```

How it works:

- The setup only copies the files to `%LOCALAPPDATA%\Programs\SPX` (no admin rights) and then runs
  `SPX.exe --install`, which makes the shortcuts, the Apps & features entry and the scheduled tasks.
  Uninstalling stays SPX's own (`SPX.exe --uninstall`), so the setup registers no uninstaller of its own.
- Settings, stats and logs in the SPX folder are kept on every update; the old `_internal` folder is replaced.
- Updates from SPX 2.11 and newer run the setup with `/SILENT /SUPPRESSMSGBOXES /NORESTART /LAUNCH`
  (progress bar only, SPX opens again) or `/VERYSILENT ...` for the background auto-update.
- SPX 2.2 - 2.10 start a downloaded update with `--update` only. The setup recognises that, skips every page,
  installs and opens SPX again, so older versions update to the setup without any change on their side.
