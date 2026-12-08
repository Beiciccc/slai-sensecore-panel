#!/bin/sh
# Install SLAI 算力面板 for the current user. No root needed; only files under the home
# directory are written (program files, a launcher in ~/.local/bin, a menu entry and icons).
#
#   sh install.sh              install or update
#   sh install.sh --open       install, then start the app
#   sh install.sh --uninstall  remove the app; the data directory is kept
#
# The script finds out by itself what it is installing:
#   source  packaging/linux/install.sh inside a checkout: the scpanel package is copied and
#           run with the system Python, the one most likely to have PyGObject for the tray
#   binary  install.sh next to slai-panel/slai-panel, as in the release archive made by
#           packaging/linux/build.sh: the PyInstaller build is copied as it is
#
# Written for POSIX sh. Variables next to Chinese text are written as ${NAME}, because some
# shells read the bytes of a following Chinese character as part of the name.

set -eu
# With CDPATH exported, cd prints the folder it changed to, and SCRIPT_DIR="$(cd ...)" below
# would capture that path twice.
unset CDPATH

APP_ID="slai-panel"
APP_NAME="SLAI 算力面板"
ICON_SIZES="48 128 256 512"

say() {
    printf '%s\n' "$*"
}

die() {
    printf 'install.sh: %s\n' "$*" >&2
    exit 1
}

[ -n "${HOME:-}" ] || die "没有设置 HOME"

# Same locations as the app itself uses (scpanel/paths.py, scpanel/desktop/autostart.py).
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
BIN_DIR="$HOME/.local/bin"
LAUNCHER="$BIN_DIR/$APP_ID"
APP_DIR="$DATA_HOME/$APP_ID"
DESKTOP_DIR="$DATA_HOME/applications"
DESKTOP_FILE="$DESKTOP_DIR/$APP_ID.desktop"
ICON_ROOT="$DATA_HOME/icons/hicolor"
AUTOSTART_FILE="$CONFIG_HOME/autostart/$APP_ID.desktop"
PANEL_DATA="${SCPANEL_HOME:-$DATA_HOME/scpanel}"

usage() {
    cat <<EOF
用法：sh install.sh [--open | --uninstall]

  （不带参数）  为当前用户安装或更新 ${APP_NAME}，不需要 sudo
  --open        安装后立即打开
  --uninstall   卸载；数据目录 ${PANEL_DATA} 会保留
EOF
}

ACTION="install"
OPEN_AFTER=0
for arg in "$@"; do
    case "$arg" in
        --open) OPEN_AFTER=1 ;;
        --uninstall) ACTION="uninstall" ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            printf 'install.sh: 未知参数 %s\n\n' "$arg" >&2
            usage >&2
            exit 2
            ;;
    esac
done
if [ "$ACTION" = "uninstall" ] && [ "$OPEN_AFTER" = 1 ]; then
    die "--open 不能和 --uninstall 一起用"
fi

case "$(uname -s)" in
    Linux) ;;
    Darwin) die "这是 Linux 的安装脚本；macOS 请用 macos/install.sh" ;;
    *) die "这个脚本只支持 Linux" ;;
esac

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd -P)"
SCRIPT_PATH="$SCRIPT_DIR/$(basename "$0")"

# Quote $1 for a sh script: '...' with every ' written as '\''.
sh_quote() {
    printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}

# Quote $1 as one argument of a desktop entry Exec key: inside double quotes " ` $ \ get a
# backslash; then the file format's own escaping doubles every backslash, and % is doubled
# so it is not read as a field code.
exec_quote() {
    printf '"%s"' "$(printf '%s' "$1" | sed -e 's/[\\"`$]/\\&/g' -e 's/\\/\\\\/g' -e 's/%/%%/g')"
}

# Run a command from the home directory. Nothing is then picked up from the folder install.sh
# was started in (such as the checkout), and a copy started here does not keep that folder as
# its working directory, so the checkout can be deleted after installing.
from_home() {
    (cd "$HOME" 2>/dev/null || cd /; exec "$@")
}

# True if our launcher (not some other program of the same name) is installed.
our_launcher() {
    [ -f "$LAUNCHER" ] && grep -q "SCPANEL_LAUNCHER=" "$LAUNCHER" 2>/dev/null
}

# True if a copy of the app is running on data directory $1: it keeps its process id in
# desktop.json there, and a file left behind by a crash names a process that is gone.
is_running() {
    [ -f "$1/desktop.json" ] || return 1
    pid="$(sed -n 's/.*"pid"[[:space:]]*:[[:space:]]*\([0-9][0-9]*\).*/\1/p' "$1/desktop.json" \
        | head -n 1)"
    [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null
}

# Ask the copy running on data directory $1 to quit (extra arguments go to the launcher);
# "app --quit" returns once it has let go of its data directory. Returns 0 if one was running.
quit_running() {
    state_dir="$1"
    shift
    is_running "$state_dir" || return 1
    our_launcher || return 1
    say "正在让运行中的 ${APP_NAME} 退出…"
    from_home "$LAUNCHER" app "$@" --quit >/dev/null 2>&1 || true
    return 0
}

refresh_caches() {
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database -q "$DESKTOP_DIR" >/dev/null 2>&1 || true
    fi
    if [ -d "$ICON_ROOT" ]; then
        # A newer mtime on the theme folder makes running programs rescan it and marks any
        # existing icon-theme.cache as out of date (this is what xdg-icon-resource does).
        touch "$ICON_ROOT" 2>/dev/null || true
        # Never create a cache: the user's hicolor folder has no index.theme, and GTK reads a
        # current cache instead of the size folders, so icons other programs add later would
        # not show up. A cache someone else made is brought up to date to include ours.
        if [ -f "$ICON_ROOT/icon-theme.cache" ] \
            && command -v gtk-update-icon-cache >/dev/null 2>&1; then
            gtk-update-icon-cache -q -f -t "$ICON_ROOT" >/dev/null 2>&1 || true
        fi
    fi
}

# ------------------------------------------------------------------ uninstall

if [ "$ACTION" = "uninstall" ]; then
    quit_running "$PANEL_DATA" || true
    quit_running "$PANEL_DATA/demo" --demo || true
    if our_launcher; then
        rm -f "$LAUNCHER"
    fi
    rm -f "$DESKTOP_FILE" "$AUTOSTART_FILE"
    for size in $ICON_SIZES; do
        rm -f "$ICON_ROOT/${size}x${size}/apps/$APP_ID.png"
    done
    # This removes the copy of this script too; sh has already opened it, so that is fine.
    rm -rf "$APP_DIR"
    refresh_caches
    say "已卸载 ${APP_NAME}。"
    say "数据目录保留在 ${PANEL_DATA}（设置、数据库和日志），不需要了可以手动删除。"
    exit 0
fi

# ------------------------------------------------------------------ install

if [ -f "$SCRIPT_DIR/slai-panel/slai-panel" ] && [ -x "$SCRIPT_DIR/slai-panel/slai-panel" ]; then
    MODE="binary"
elif [ -f "$SCRIPT_DIR/../../scpanel/__main__.py" ]; then
    MODE="source"
    SRC_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd -P)"
else
    die "找不到要安装的程序：请在仓库里运行 packaging/linux/install.sh，或在解压后的预编译包目录里运行 ./install.sh"
fi

PYTHON=""
python_ok() {
    "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1
}
if [ "$MODE" = "source" ]; then
    # The system Python comes first: python3-gi (the tray) is packaged for it, not for
    # interpreters from pyenv, conda or similar.
    if [ -x /usr/bin/python3 ] && python_ok /usr/bin/python3; then
        PYTHON="/usr/bin/python3"
    else
        found="$(command -v python3 2>/dev/null || true)"
        if [ -n "$found" ] && python_ok "$found"; then
            PYTHON="$found"
        fi
    fi
    [ -n "$PYTHON" ] || die "需要 Python 3.9 或更新版本，但没有找到。可以先安装 python3，\
或从 Releases 下载预编译包，解压后运行里面的 install.sh"
fi

# The source install runs as  python -c "$RUN_CODE" <program folder> <arguments>.  RUN_CODE
# puts the program folder first on sys.path, drops '' (the current directory) and then runs
# the package the way "python -m scpanel" does. Plain -m would put the current directory
# first, so a checkout or a stray json.py in the folder the app is started from would be
# imported instead of the installed copy. Only sys (built in, never read from a folder) is
# imported before the path is fixed: runpy itself pulls in re, typing, enum and more, which a
# stray ~/re.py would otherwise replace. Filtering out '' (rather than replacing sys.path[0])
# is also right when PYTHONSAFEPATH has already left it out.
RUN_CODE='import sys; sys.path[:] = [sys.argv.pop(1)] + [p for p in sys.path if p != ""]; import runpy; runpy.run_module("scpanel", run_name="__main__", alter_sys=True)'

mkdir -p "$APP_DIR"
STAGE="$APP_DIR/.install.$$"
cleanup() {
    rm -rf "$STAGE" "$LAUNCHER.tmp.$$" "$DESKTOP_FILE.tmp.$$"
    # A first install that stopped early (say the trial run below failed) leaves no empty
    # folder behind; rmdir leaves a folder that has files in it alone.
    rmdir "$APP_DIR" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
rm -rf "$STAGE"
mkdir -p "$STAGE"

# Copy into a staging folder first, so a failed copy leaves the old installation alone.
if [ "$MODE" = "source" ]; then
    mkdir "$STAGE/program"
    cp -R "$SRC_ROOT/scpanel" "$STAGE/program/scpanel"
    find "$STAGE/program" -name __pycache__ -prune -exec rm -rf {} +
    find "$STAGE/program" -type f \( -name '*.py[co]' -o -name '._*' -o -name .DS_Store \) \
        -exec rm -f {} +
    PROGRAM_DIR="$APP_DIR/lib"
    ICON_SRC="$PROGRAM_DIR/scpanel/desktop/icons"
else
    cp -RP "$SCRIPT_DIR/slai-panel" "$STAGE/program"
    PROGRAM_DIR="$APP_DIR/bundle"
    ICON_SRC=""
fi
cp "$SCRIPT_PATH" "$STAGE/install.sh"

# Try the new program while the installed one is still untouched and still running, so a
# build that cannot run here (a C library that is too old for the binary, a missing
# interpreter feature) ends the update before anything is stopped or replaced. The source
# copy runs with -B so the trial leaves no __pycache__ behind in the files that get installed.
if [ "$MODE" = "source" ]; then
    if ! TRIAL="$( (unset PYTHONPATH PYTHONHOME
            from_home "$PYTHON" -B -c "$RUN_CODE" "$STAGE/program" version) 2>&1)"; then
        printf '%s\n' "$TRIAL" >&2
        die "新版本用 ${PYTHON} 无法运行（见上面的输出），已有的安装没有改动"
    fi
else
    if ! TRIAL="$(from_home "$STAGE/program/$APP_ID" version 2>&1)"; then
        printf '%s\n' "$TRIAL" >&2
        die "预编译版在这台机器上无法运行（见上面的输出；需要 x86_64 和 glibc 2.31 或更新），\
已有的安装没有改动。可以改用源码安装：克隆仓库后运行 sh packaging/linux/install.sh"
    fi
fi

# An update must not replace files under a running copy: a PyInstaller build reads modules
# from its own files on demand. The copy that was running is started again afterwards.
WAS_RUNNING=0
if quit_running "$PANEL_DATA"; then
    WAS_RUNNING=1
fi
quit_running "$PANEL_DATA/demo" --demo || true

mkdir -p "$BIN_DIR" "$DESKTOP_DIR"
rm -rf "$APP_DIR/lib" "$APP_DIR/bundle"
mv "$STAGE/program" "$PROGRAM_DIR"
mv -f "$STAGE/install.sh" "$APP_DIR/install.sh"
chmod 755 "$APP_DIR/install.sh"
rm -rf "$STAGE"

if [ "$MODE" = "binary" ]; then
    # PyInstaller 6 keeps data files in _internal/; older layouts put them next to the program.
    for dir in "$PROGRAM_DIR/_internal/scpanel/desktop/icons" \
        "$PROGRAM_DIR/scpanel/desktop/icons"; do
        if [ -d "$dir" ]; then
            ICON_SRC="$dir"
            break
        fi
    done
fi

# The launcher carries its own absolute path in SCPANEL_LAUNCHER. A source install writes
# that path into the login item (开机自动启动); the prebuilt program writes its own path,
# bundle/slai-panel, instead. Both paths stay the same across updates.
{
    printf '#!/bin/sh\n'
    printf '# %s launcher, written by install.sh. Reinstalling replaces this file.\n' "$APP_ID"
    printf 'SCPANEL_LAUNCHER=%s\n' "$(sh_quote "$LAUNCHER")"
    printf 'export SCPANEL_LAUNCHER\n'
    printf '[ "$#" -gt 0 ] || set -- app\n'
    if [ "$MODE" = "source" ]; then
        # Only our package on the path: no PYTHONPATH or PYTHONHOME from a conda or virtual
        # environment, which would break the system interpreter. RUN_CODE (above) takes the
        # program folder as its first argument and ignores the current directory.
        printf 'unset PYTHONPATH PYTHONHOME\n'
        printf 'exec %s -c %s %s "$@"\n' "$(sh_quote "$PYTHON")" "$(sh_quote "$RUN_CODE")" \
            "$(sh_quote "$PROGRAM_DIR")"
    else
        printf 'exec %s "$@"\n' "$(sh_quote "$PROGRAM_DIR/$APP_ID")"
    fi
} > "$LAUNCHER.tmp.$$"
chmod 755 "$LAUNCHER.tmp.$$"
mv -f "$LAUNCHER.tmp.$$" "$LAUNCHER"

EXEC="$(exec_quote "$LAUNCHER")"
cat > "$DESKTOP_FILE.tmp.$$" <<EOF
[Desktop Entry]
Type=Application
Version=1.1
Name=${APP_NAME}
Name[en]=SLAI Panel
GenericName=算力面板
GenericName[en]=Compute Panel
Comment=SenseCore 工作空间的只读实时算力面板
Comment[en]=Read-only live dashboard for SenseCore workspaces
Exec=${EXEC} app
Icon=${APP_ID}
Terminal=false
StartupNotify=false
Categories=System;Monitor;
Keywords=SenseCore;sco;GPU;算力;任务;
X-GNOME-UsesNotifications=true
Actions=Quit;

[Desktop Action Quit]
Name=退出
Name[en]=Quit
Exec=${EXEC} app --quit
EOF
mv -f "$DESKTOP_FILE.tmp.$$" "$DESKTOP_FILE"

if [ -n "$ICON_SRC" ]; then
    for size in $ICON_SIZES; do
        if [ -f "$ICON_SRC/app-$size.png" ]; then
            mkdir -p "$ICON_ROOT/${size}x${size}/apps"
            cp "$ICON_SRC/app-$size.png" "$ICON_ROOT/${size}x${size}/apps/$APP_ID.png"
        fi
    done
else
    say "提示：程序包里没有图标文件，应用菜单里会显示默认图标。" >&2
fi
refresh_caches

# The program itself was tried before anything was replaced; this run checks the launcher
# written above. PYTHONDONTWRITEBYTECODE keeps the installed files exactly as copied.
if ! VERSION_TEXT="$(from_home env PYTHONDONTWRITEBYTECODE=1 "$LAUNCHER" version 2>&1)"; then
    printf '%s\n' "$VERSION_TEXT" >&2
    die "文件已装好，但试运行 ${LAUNCHER} version 失败（见上面的输出）"
fi

# An existing login item is left to the app: "refresh" keeps an item the user switched off,
# keeps its --data-dir, and rewrites the item only if the program it names is gone (say a
# binary install replaced by a source one) or it starts the app from a source checkout
# (python3 -m scpanel with Path=), which this install replaces. Writing it afresh here would
# undo the user's choices.
if [ -f "$AUTOSTART_FILE" ]; then
    from_home "$LAUNCHER" app --autostart refresh >/dev/null 2>&1 || true
fi

if [ "$MODE" = "source" ]; then
    WHAT="源码安装，Python：${PYTHON}"
else
    WHAT="预编译版"
fi
say ""
say "已安装 ${APP_NAME}（${VERSION_TEXT#scpanel }，${WHAT}）"
say "  启动命令：${LAUNCHER}"
say "  程序文件：${PROGRAM_DIR}"
say "  菜单项：  ${DESKTOP_FILE}"
say "  数据目录：${PANEL_DATA}"
say ""
say "打开：在应用菜单里点“${APP_NAME}”，或运行 ${APP_ID}"
say "退出：托盘图标菜单里选“退出”；没有托盘图标时在应用菜单里右键选“退出”，或运行 ${APP_ID} app --quit"
say "开机自动启动：托盘菜单里勾选，或运行 ${APP_ID} app --autostart on"
say "卸载：sh ${APP_DIR}/install.sh --uninstall"

if [ "$MODE" = "source" ]; then
    TRAY_CHECK='
import gi
gi.require_version("Gtk", "3.0")
for ns in ("AyatanaAppIndicator3", "AppIndicator3"):
    try:
        gi.require_version(ns, "0.1")
        break
    except ValueError:
        pass
else:
    raise SystemExit(1)
'
    if ! "$PYTHON" -c "$TRAY_CHECK" >/dev/null 2>&1; then
        say ""
        say "提示：没有检测到托盘图标需要的库，面板照常能用，只是没有托盘图标。要托盘图标请安装："
        say "  Debian/Ubuntu：sudo apt install python3-gi gir1.2-ayatanaappindicator3-0.1"
        say "  Fedora：      sudo dnf install python3-gobject libayatana-appindicator-gtk3"
        say "GNOME 桌面还需要启用 AppIndicator 扩展（Ubuntu 默认已启用）。"
    fi
fi

case ":${PATH:-}:" in
    *":$BIN_DIR:"*) ;;
    *)
        say ""
        say "提示：${BIN_DIR} 不在 PATH 里，终端里要用完整路径 ${LAUNCHER}，"
        say "或把 export PATH=\"\$HOME/.local/bin:\$PATH\" 加进 ~/.profile 后重新登录。"
        ;;
esac

if [ "$OPEN_AFTER" = 1 ] || [ "$WAS_RUNNING" = 1 ]; then
    if [ "$OPEN_AFTER" = 1 ]; then
        from_home nohup "$LAUNCHER" app </dev/null >/dev/null 2>&1 &
    else
        from_home nohup "$LAUNCHER" app --background </dev/null >/dev/null 2>&1 &
    fi
    say ""
    if [ "$OPEN_AFTER" = 1 ]; then
        say "已启动 ${APP_NAME}。"
    else
        say "更新前 ${APP_NAME} 正在运行，已在后台重新启动。"
    fi
fi
