# PyInstaller recipe for the Windows desktop app: one self-contained ADU.exe.
# Built automatically by .github/workflows/windows-exe.yml (PyInstaller can't build
# Windows programs on a Mac). On a Windows PC you can also run:
#     py -m pip install -r requirements.txt pyinstaller pillow
#     py -m PyInstaller --noconfirm packaging\ADU-windows.spec      ->  dist\ADU.exe
import os

ROOT = os.path.dirname(SPECPATH)

a = Analysis(
    [os.path.join(ROOT, "adu.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[],
    hiddenimports=["webview.platforms.edgechromium", "webview.platforms.winforms", "clr",
                   "qrcode.image.svg", "speech_recognition", "pyaudio",
                   "pyttsx3.drivers", "pyttsx3.drivers.sapi5"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # Training-only and unused libraries: keeps the .exe small.
    excludes=["pandas", "sklearn", "scipy", "numpy", "matplotlib", "pyarrow", "IPython", "jupyter",
              "notebook", "kaggle", "PIL", "PyInstaller", "tkinter", "pytest"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="ADU",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,                 # a window app, no black console box
    disable_windowed_traceback=False,
    icon=os.path.join(ROOT, "assets", "ADU.ico"),
)
