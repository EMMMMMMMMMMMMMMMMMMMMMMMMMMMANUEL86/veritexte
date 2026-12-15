# -*- mode: python ; coding: utf-8 -*-
# Construction :  pyinstaller packaging/veritexte.spec --noconfirm
# Résultat : dist/VeriTexte/ (Windows, Linux) ou dist/VeriTexte.app (macOS).
# Les modèles (~800 Mo) ne sont pas inclus : ils sont téléchargés au premier usage.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

HERE = Path(SPECPATH)
sys.path.insert(0, str(HERE))
import make_icons  # noqa: E402

make_icons.main(HERE / "build-icons")
icon = HERE / "build-icons" / ("veritexte.ico" if sys.platform == "win32" else "veritexte.icns")

datas = collect_data_files("veritexte") + collect_data_files("fastembed") + collect_data_files("webview")
for dist in ("hf_xet", "huggingface_hub", "fastembed", "onnxruntime", "tokenizers"):
    try:
        datas += copy_metadata(dist)
    except Exception:  # paquet absent sur cette plateforme
        pass
hidden = (
    collect_submodules("uvicorn")
    + collect_submodules("veritexte")
    + collect_submodules("fastembed")
    + ["webview"]
)
# Linux : la fenêtre utiliserait GTK ou Qt, trop lourds à embarquer ; l'application
# s'ouvre alors dans le navigateur. Windows (WebView2) et macOS (WebKit) ont une fenêtre.
excludes = ["PyQt5", "PyQt6", "PySide2", "PySide6", "qtpy", "tkinter", "matplotlib", "IPython", "pytest"]

a = Analysis(
    [str(HERE / "veritexte_pc.py")],
    pathex=[str(HERE.parent)],
    datas=datas,
    hiddenimports=hidden,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="VeriTexte",
    console=False,
    icon=str(icon),
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="VeriTexte", upx=False)
if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="VeriTexte.app",
        icon=str(icon),
        bundle_identifier="org.veritexte.app",
        info_plist={
            "CFBundleDisplayName": "VériTexte",
            "CFBundleShortVersionString": "0.6.0",
            "NSHighResolutionCapable": True,
        },
    )
