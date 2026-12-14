# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['spx.py'],
    pathex=[],
    binaries=[],
    datas=[('spx.ico', '.'), ('spx_logo.png', '.'), ('lang', 'lang')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

# One-folder build, no UPX: a plain exe plus its files in _internal. Antivirus engines trust this far more
# than a one-file exe that unpacks itself to the temp folder, or a UPX-packed one. The setup (installer/spx.iss)
# delivers the folder; see installer/README.md.
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='SPX',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version='spx_version.txt',
    icon=['spx.ico'],
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='SPX',
)
