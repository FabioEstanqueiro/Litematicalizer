# PyInstaller recipe for Litematicalizer.exe: one file that opens the app in its own
# window (pywebview + Microsoft Edge WebView2), with the app's page and block data inside. Build it with build-exe.bat (or: pyinstaller packaging/litematicalizer.spec).
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

root = Path(SPECPATH).parent
datas = [
    (str(root / "litematicalizer" / "web" / "static"), "litematicalizer/web/static"),
    (str(root / "litematicalizer" / "data"), "litematicalizer/data"),
    (str(root / "packaging" / "logo.png"), "."),
]
datas += collect_data_files("trimesh") + collect_data_files("webview")
binaries = collect_dynamic_libs("webview")  # WebView2 loader and .NET glue on Windows
hidden = collect_submodules("litematicalizer") + collect_submodules("trimesh.exchange") + ["nbtlib", "webview"]
if sys.platform == "win32":
    hidden += ["clr", "webview.platforms.winforms", "webview.platforms.edgechromium"]

a = Analysis(
    [str(root / "packaging" / "litematicalizer_app.py")],
    pathex=[str(root)],
    datas=datas,
    binaries=binaries,
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "torch", "PyQt5", "PyQt6", "PySide2", "PySide6",
              "webview.platforms.qt", "webview.platforms.gtk", "webview.platforms.cocoa", "webview.platforms.android"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="Litematicalizer",
    console=False,  # its own window only; messages go to ~/.litematicalizer/app.log
    upx=False,
    icon=str(root / "packaging" / "logo.ico"),
)
