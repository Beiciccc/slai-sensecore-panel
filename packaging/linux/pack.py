"""Pack the Linux PyInstaller build into the release archive (used by build.sh).

    python3 packaging/linux/pack.py --dist dist --version 0.2.0 --arch x86_64

writes dist/slai-panel-<version>-linux-<arch>.tar.gz with a single top-level folder:

    slai-panel-<version>/slai-panel/    the onedir build (dist/slai-panel)
    slai-panel-<version>/install.sh     the installer; next to slai-panel/slai-panel it
                                        installs the binary build
    slai-panel-<version>/README.txt
    slai-panel-<version>/LICENSE

Written with tarfile rather than tar so the archive is the same from GNU and BSD tar:
owners are reset to root and the installer is always executable.
"""

import argparse
import io
import os
import sys
import tarfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
APP_ID = "slai-panel"
JUNK = (".DS_Store",)

README = """SLAI 算力面板 {version}（Linux {arch} 预编译版）

安装：在这个目录里运行 ./install.sh（只装给当前用户，不需要 sudo；加 --open 装完立即打开）。
之后从应用菜单打开“SLAI 算力面板”，或在终端运行 slai-panel。使用前需要先装好 sco 命令行工具。
卸载：sh ~/.local/share/slai-panel/install.sh --uninstall（数据目录 ~/.local/share/scpanel 会保留）。
说明文档：https://github.com/Beiciccc/slai-sensecore-panel
"""


def archive_name(version, arch):
    return "%s-%s-linux-%s.tar.gz" % (APP_ID, version, arch)


def _normalise(info):
    """Drop build-machine details (owner names, AppleDouble files) from an entry."""
    base = os.path.basename(info.name)
    if base in JUNK or base.startswith("._") or base == "__pycache__":
        return None
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info


def _mtime():
    # SOURCE_DATE_EPOCH is the usual way to ask for a reproducible timestamp.
    epoch = os.environ.get("SOURCE_DATE_EPOCH", "")
    return int(epoch) if epoch.isdigit() else int(time.time())


def _add_bytes(tar, name, data, mode):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = mode
    info.mtime = _mtime()
    tar.addfile(_normalise(info), io.BytesIO(data))


def _add_dir(tar, name):
    info = tarfile.TarInfo(name)
    info.type = tarfile.DIRTYPE
    info.mode = 0o755
    info.mtime = _mtime()
    tar.addfile(_normalise(info))


def pack(dist, version, arch, installer=None, license_path=None):
    """Create the archive and return its path."""
    build = os.path.join(dist, APP_ID)
    exe = os.path.join(build, APP_ID)
    if not (os.path.isfile(exe) and os.access(exe, os.X_OK)):
        raise SystemExit("pack.py: 构建结果不存在或不可执行：%s" % exe)
    installer = installer or os.path.join(HERE, "install.sh")
    license_path = license_path or os.path.join(ROOT, "LICENSE")
    top = "%s-%s" % (APP_ID, version)
    out = os.path.join(dist, archive_name(version, arch))
    tmp = out + ".tmp"
    with tarfile.open(tmp, "w:gz", format=tarfile.PAX_FORMAT) as tar:
        _add_dir(tar, top)
        tar.add(build, arcname=top + "/" + APP_ID, recursive=True, filter=_normalise)
        with open(installer, "rb") as f:
            _add_bytes(tar, top + "/install.sh", f.read(), 0o755)
        readme = README.format(version=version, arch=arch).encode("utf-8")
        _add_bytes(tar, top + "/README.txt", readme, 0o644)
        if os.path.isfile(license_path):
            with open(license_path, "rb") as f:
                _add_bytes(tar, top + "/LICENSE", f.read(), 0o644)
    os.replace(tmp, out)
    return out


def main(argv=None):
    p = argparse.ArgumentParser(description="打包 Linux 预编译版")
    p.add_argument("--dist", required=True, help="PyInstaller 输出目录（含 slai-panel/）")
    p.add_argument("--version", required=True)
    p.add_argument("--arch", required=True, help="例如 x86_64")
    args = p.parse_args(argv)
    print(pack(os.path.abspath(args.dist), args.version, args.arch))
    return 0


if __name__ == "__main__":
    sys.exit(main())
