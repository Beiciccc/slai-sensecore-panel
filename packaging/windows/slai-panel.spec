# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 6 spec for the Windows build. Run it through build.ps1, which pins the version:
#
#   python -m PyInstaller --noconfirm --clean --distpath dist --workpath build\pyinstaller ^
#       packaging\windows\slai-panel.spec
#
# Output: dist\SLAI Panel\ with "SLAI Panel.exe" (tray app, no console) and "scpanel.exe"
# (the command line, with a console) sharing one _internal folder.

import os
import re

ROOT = os.path.abspath(os.path.join(SPECPATH, "..", ".."))  # noqa: F821 (set by PyInstaller)
PKG = os.path.join(ROOT, "scpanel")
APP_ICON = os.path.join(PKG, "desktop", "icons", "app.ico")
APP_NAME = "SLAI 算力面板"
COPYRIGHT = "Copyright (c) 2026 slai-sensecore-panel contributors (MIT License)"


def read_version():
    with open(os.path.join(PKG, "__init__.py"), encoding="utf-8") as f:
        m = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']', f.read(), re.M)
    if not m:
        raise SystemExit("slai-panel.spec: __version__ not found in scpanel/__init__.py")
    return m.group(1)


VERSION = read_version()


def version_tuple(version):
    # Windows wants four 16-bit numbers. Only the leading release segment counts, so a
    # pre-release never gets a higher file version than its final release: "0.3.0rc1",
    # "0.3.0.dev2" and "0.3.0+local" all give (0, 3, 0, 0), and "1.2" gives (1, 2, 0, 0).
    # Get-NumericVersion in build.ps1 must give the same numbers (tests/test_linux_desktop.py
    # compares the two).
    m = re.match(r"\d+(?:\.\d+)*", version)
    nums = [int(n) for n in (m.group(0).split(".") if m else [])][:4]
    return tuple((nums + [0, 0, 0, 0])[:4])


def write_version_file(exe_name, description):
    """A version-info file in PyInstaller's text format (read back with eval)."""
    vt = version_tuple(VERSION)
    strings = [("CompanyName", APP_NAME + " contributors"), ("FileDescription", description),
               ("FileVersion", VERSION), ("InternalName", os.path.splitext(exe_name)[0]),
               ("LegalCopyright", COPYRIGHT), ("OriginalFilename", exe_name),
               ("ProductName", APP_NAME), ("ProductVersion", VERSION)]
    body = (
        "# UTF-8\n"
        "VSVersionInfo(\n"
        "  ffi=FixedFileInfo(filevers=%r, prodvers=%r, mask=0x3f, flags=0x0, OS=0x40004,\n"
        "                    fileType=0x1, subtype=0x0, date=(0, 0)),\n"
        "  kids=[\n"
        "    StringFileInfo([StringTable('080404B0', [\n"
        "%s\n"
        "    ])]),\n"
        # 0x0804 = Chinese (Simplified, China), 1200 = UTF-16
        "    VarFileInfo([VarStruct('Translation', [0x0804, 1200])])\n"
        "  ]\n"
        ")\n"
    ) % (vt, vt, ",\n".join("      StringStruct(%r, %r)" % kv for kv in strings))
    os.makedirs(workpath, exist_ok=True)  # noqa: F821 (set by PyInstaller)
    path = os.path.join(workpath, "version-%s.txt" % os.path.splitext(exe_name)[0])  # noqa: F821
    with open(path, "w", encoding="utf-8") as f:
        f.write(body)
    return path


def tree(src, dest):
    """(file, folder) pairs for everything under ``src``, skipping hidden files and caches."""
    pairs = []
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d != "__pycache__")
        rel = os.path.relpath(dirpath, src)
        target = dest if rel == "." else dest + "/" + rel.replace(os.sep, "/")
        for name in sorted(filenames):
            if not name.startswith(".") and not name.endswith((".pyc", ".pyo")):
                pairs.append((os.path.join(dirpath, name), target))
    return pairs


def submodules(package_dir, package):
    names = [package]
    for name in sorted(os.listdir(package_dir)):
        if name.endswith(".py") and name != "__init__.py" and not name.startswith("."):
            names.append(package + "." + name[:-3])
    return names


# The web front end and the icons are read from disk next to the modules (paths.web_dir and
# the desktop shell use __file__), so they go to the same relative place inside _internal.
DATAS = tree(os.path.join(PKG, "web"), "scpanel/web") + \
    tree(os.path.join(PKG, "desktop", "icons"), "scpanel/desktop/icons")

# The desktop shell imports its platform module (win32 / linux) lazily, and the demo data
# only for --demo; list every module so none depends on import analysis.
HIDDEN = submodules(PKG, "scpanel") + submodules(os.path.join(PKG, "desktop"), "scpanel.desktop")

EXCLUDES = ["tkinter", "_tkinter", "turtle", "turtledemo", "idlelib", "unittest", "test",
            "lib2to3", "pydoc_data", "ensurepip", "venv", "distutils", "setuptools", "pip"]


def analysis(script):
    return Analysis(  # noqa: F821 (set by PyInstaller)
        [os.path.join(ROOT, "packaging", script)],
        pathex=[ROOT],
        binaries=[],
        datas=DATAS,
        hiddenimports=HIDDEN,
        hookspath=[],
        hooksconfig={},
        runtime_hooks=[],
        excludes=EXCLUDES,
        noarchive=False,
        optimize=0,
    )


def executable(a, name, console, description):
    return EXE(  # noqa: F821 (set by PyInstaller)
        PYZ(a.pure),  # noqa: F821
        a.scripts,
        [],
        exclude_binaries=True,
        name=name,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=console,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=APP_ICON,
        version=write_version_file(name + ".exe", description),
    )


app = analysis("entry_app.py")
cli = analysis("entry_cli.py")

app_exe = executable(app, "SLAI Panel", False, APP_NAME)
cli_exe = executable(cli, "scpanel", True, APP_NAME + "（命令行）")

coll = COLLECT(  # noqa: F821 (set by PyInstaller)
    app_exe,
    app.binaries,
    app.datas,
    cli_exe,
    cli.binaries,
    cli.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="SLAI Panel",
)
