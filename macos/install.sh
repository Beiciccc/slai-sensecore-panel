#!/bin/bash
# Build the app and install it into ~/Applications (no sudo needed).
# Only "SLAI Panel.app" there is replaced; nothing else in the folder is touched.
#
#   macos/install.sh          build and install
#   macos/install.sh --open   also open the app afterwards

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_NAME="SLAI Panel"
SRC="$ROOT/dist/$APP_NAME.app"
DEST_DIR="$HOME/Applications"
DEST="$DEST_DIR/$APP_NAME.app"
OPEN_AFTER=0

for arg in "$@"; do
    case "$arg" in
        --open) OPEN_AFTER=1 ;;
        -h|--help)
            echo "用法：macos/install.sh [--open]"
            exit 0
            ;;
        *)
            echo "install.sh: 未知参数 $arg" >&2
            exit 2
            ;;
    esac
done

# Only one copy runs at a time, so ask for any running copy to be quit first. Only this
# user's processes count: on a shared Mac another user's copy does not block the install.
if pgrep -x -u "$(id -u)" SLAIPanel >/dev/null 2>&1; then
    echo "SLAI 算力面板正在运行。请先点菜单栏图标，选“退出 SLAI 算力面板”，再重新运行本脚本。" >&2
    exit 1
fi

"$ROOT/macos/build.sh"
[ -d "$SRC" ] || { echo "install.sh: 构建结果不存在：$SRC" >&2; exit 1; }

mkdir -p "$DEST_DIR"
TMP="$DEST_DIR/.$APP_NAME.app.installing.$$"
rm -rf "$TMP"
# The signature lives in the bundle's files; extended attributes (for example the Finder
# information that iCloud adds to dist/) are left behind so the copy verifies cleanly.
ditto --norsrc --noextattr "$SRC" "$TMP"
codesign --verify --deep --strict "$TMP" || { rm -rf "$TMP"; echo "install.sh: 签名校验失败" >&2; exit 1; }
rm -rf "$DEST"
mv "$TMP" "$DEST"

cat <<EOF

已安装：$DEST

首次打开：
  1. 在 Finder 里打开“个人文件夹 → 应用程序”，双击“SLAI 算力面板”；
     或在终端运行：open "$DEST"
  2. 本机构建的应用没有隔离标记，一般可以直接打开。若系统提示“无法验证开发者”，
     先关掉提示，再到“系统设置 → 隐私与安全性”，在页面下方点“仍要打开”。
     在 macOS 13 和 14 上也可以按住 Control 点按应用，选“打开”；macOS 15 起这个办法已经无效。
  3. 打开后菜单栏会出现学院标识图标，并显示“运行/排队”数量；第一次使用会进入设置向导。
     系统询问是否允许通知时请选“允许”，任务开跑、结束、失败时会收到提醒。
  4. 想开机自动启动：点菜单栏图标，勾选“开机自动启动”。
EOF

if [ "$OPEN_AFTER" = "1" ]; then
    open "$DEST"
fi
