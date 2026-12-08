#!/bin/sh
# Build the Linux binary release with PyInstaller:
#
#   dist/slai-panel/                               onedir build; the program is slai-panel inside
#   dist/slai-panel-<version>-linux-<arch>.tar.gz  that build plus install.sh and README.txt
#
# Needs Linux with Python 3.9+ (and its venv module) and network access for pip. PyInstaller
# goes into a throwaway virtual environment, so nothing is installed into the system Python.
# The release is built in the python:3.11-slim-bullseye container (glibc 2.31), so the
# program also runs on older distributions; the script therefore sticks to POSIX sh,
# coreutils and python3:
#
#   docker run --rm -v "$PWD":/src -w /src python:3.11-slim-bullseye sh packaging/linux/build.sh
#   PYTHON=python3.12 sh packaging/linux/build.sh
#
# Run as root in a container, the script hands dist/ back to the owner of the checkout when it
# ends, and nothing writes __pycache__ into the checkout, so no root-owned files are left there.
#
# The binary has no tray icon: PyGObject comes from the distribution and cannot be bundled.
# It runs without one (notifications, menu entry, "app --quit"); a source install has the tray.

set -eu
# With CDPATH exported, cd prints the folder it changed to, and ROOT="$(cd ...)" below would
# capture that path twice.
unset CDPATH

# Keep in step with packaging/windows/build.ps1.
PYINSTALLER_VERSION="6.22.3"
APP_ID="slai-panel"

die() {
    printf 'build.sh: %s\n' "$*" >&2
    exit 1
}

[ "$(uname -s)" = "Linux" ] || die "只能在 Linux 上构建（PyInstaller 不能跨系统打包）"

ROOT="$(cd "$(dirname "$0")/../.." && pwd -P)"
DIST="$ROOT/dist"
PYTHON="${PYTHON:-python3}"
command -v "$PYTHON" >/dev/null 2>&1 || die "找不到 ${PYTHON}"
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' \
    || die "需要 Python 3.9 或更新版本"

READ_VERSION='import sys; sys.path.insert(0, sys.argv[1]); import scpanel
print(scpanel.__version__)'
# -B: importing scpanel must not write scpanel/__pycache__ into the checkout. -I ignores
# PYTHONDONTWRITEBYTECODE, so the option has to be given here.
VERSION="$("$PYTHON" -I -B -c "$READ_VERSION" "$ROOT")" || die "无法从 scpanel/__init__.py 读取版本号"
[ -n "$VERSION" ] || die "无法从 scpanel/__init__.py 读取版本号"
ARCH="$(uname -m)"

# PyInstaller calls objdump and objcopy (binutils), which slim images leave out. Inside a
# throwaway container they are installed here; anywhere else that is left to the user.
if ! command -v objdump >/dev/null 2>&1 || ! command -v objcopy >/dev/null 2>&1; then
    if [ "$(id -u)" = "0" ] && command -v apt-get >/dev/null 2>&1 \
        && { [ -f /.dockerenv ] || [ -f /run/.containerenv ]; }; then
        echo "==> 安装 binutils（PyInstaller 需要 objdump、objcopy）"
        if ! apt-get update -qq >/dev/null 2>&1; then
            # A Debian release past its support period moves to archive.debian.org, whose
            # Release files carry an expired Valid-Until date.
            sed -i -e 's|http://deb.debian.org|http://archive.debian.org|' -e '/-updates/d' \
                /etc/apt/sources.list
            apt-get -o Acquire::Check-Valid-Until=false update -qq >/dev/null \
                || die "apt-get update 失败，无法安装 binutils"
        fi
        DEBIAN_FRONTEND=noninteractive \
            apt-get install -y -qq --no-install-recommends binutils >/dev/null \
            || die "无法安装 binutils"
    else
        die "缺少 objdump/objcopy（PyInstaller 需要）：请先安装 binutils，例如 sudo apt-get install binutils"
    fi
fi

WORK="$(mktemp -d "${TMPDIR:-/tmp}/slai-panel-build.XXXXXX")"
cleanup() {
    rm -rf "$WORK"
    # The documented docker run builds as root into a bind-mounted checkout. Hand dist/ back
    # to the owner of the checkout, also after a failed build, so it can be cleaned or rebuilt
    # without sudo. Only inside a container: a root build on a host keeps root's files.
    if [ "$(id -u)" = "0" ] && { [ -f /.dockerenv ] || [ -f /run/.containerenv ]; } \
        && [ -e "$DIST" ]; then
        chown -R "$(stat -c %u:%g "$ROOT")" "$DIST" || true
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo "==> 准备 PyInstaller ${PYINSTALLER_VERSION}"
"$PYTHON" -m venv "$WORK/venv" \
    || die "无法创建虚拟环境；Debian/Ubuntu 上请先安装 python3-venv"
VPY="$WORK/venv/bin/python"
PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_ROOT_USER_ACTION=ignore \
    "$VPY" -m pip install --quiet "pyinstaller==$PYINSTALLER_VERSION"

echo "==> 构建 ${APP_ID} ${VERSION}（${ARCH}）"
rm -rf "$DIST/$APP_ID"
# The platform modules under scpanel.desktop are imported only at run time, so all
# submodules are collected explicitly. Running from the repository root (with it on
# PYTHONPATH) lets PyInstaller's helper processes import scpanel as well.
cd "$ROOT"
# PyInstaller imports every scpanel module in helper processes started from the virtual
# environment's Python, which read this variable; without it they would write __pycache__
# folders into the checkout (owned by root under docker run).
PYTHONDONTWRITEBYTECODE=1
export PYTHONDONTWRITEBYTECODE
PYTHONPATH="$ROOT" "$VPY" -m PyInstaller --noconfirm --clean --log-level WARN \
    --onedir --name "$APP_ID" \
    --distpath "$DIST" --workpath "$WORK/build" --specpath "$WORK" \
    --paths "$ROOT" \
    --add-data "$ROOT/scpanel/web:scpanel/web" \
    --add-data "$ROOT/scpanel/desktop/icons:scpanel/desktop/icons" \
    --collect-submodules scpanel \
    --exclude-module tkinter \
    --noupx \
    "$ROOT/packaging/entry_app.py"

BIN="$DIST/$APP_ID/$APP_ID"
[ -x "$BIN" ] || die "构建结果不存在：${BIN}"
echo "==> 试运行"
"$BIN" version || die "构建出的程序无法运行"

echo "==> 打包"
ARCHIVE="$("$PYTHON" -I "$ROOT/packaging/linux/pack.py" \
    --dist "$DIST" --version "$VERSION" --arch "$ARCH")"

echo ""
echo "程序目录：${DIST}/${APP_ID}"
echo "发布包：  ${ARCHIVE}"
