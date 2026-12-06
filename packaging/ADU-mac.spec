# PyInstaller recipe for the macOS desktop app (ADU.app).
# Build with:  packaging/build_mac.sh   (or: .venv/bin/pyinstaller packaging/ADU-mac.spec)
import os

ROOT = os.path.dirname(SPECPATH)

a = Analysis(
    [os.path.join(ROOT, "adu.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[],
    hiddenimports=["webview.platforms.cocoa", "qrcode.image.svg", "speech_recognition", "pyaudio"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # Training-only and unused GUI libraries: keeps the app small.
    excludes=["pandas", "sklearn", "scipy", "numpy", "matplotlib", "pyarrow", "IPython", "jupyter",
              "notebook", "kaggle", "PIL", "PyInstaller", "tkinter", "pytest"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ADU",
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
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="ADU")

app = BUNDLE(
    coll,
    name="ADU.app",
    icon=os.path.join(ROOT, "assets", "ADU.icns"),
    bundle_identifier="com.arryan2006.adu",
    version="1.0.0",
    info_plist={
        "CFBundleDisplayName": "ADU",
        "CFBundleShortVersionString": "1.0.0",
        "LSApplicationCategoryType": "public.app-category.productivity",
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": "11.0",
        "NSMicrophoneUsageDescription": "ADU listens when you press the mic button so you can talk to it.",
        "NSAppleEventsUsageDescription": "ADU opens and closes apps when you ask it to.",
        "NSLocalNetworkUsageDescription": "ADU lets your phone connect to it over Wi-Fi.",
    },
)
