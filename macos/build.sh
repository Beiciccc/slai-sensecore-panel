#!/bin/bash
# Build "dist/SLAI Panel.app": compile the shell, draw the icons from the institute emblem,
# bundle the scpanel package and sign the result ad hoc. Needs the Xcode command line tools (swiftc, iconutil, codesign).
#
#   macos/build.sh                 universal binary (arm64 + x86_64)
#   ARCHS=arm64 macos/build.sh     only the given architectures

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MACOS_DIR="$ROOT/macos"
DIST_DIR="$ROOT/dist"
APP_NAME="SLAI Panel"
APP="$DIST_DIR/$APP_NAME.app"
EXEC_NAME="SLAIPanel"
BUNDLE_ID="io.github.beiciccc.scpanel"
DISPLAY_NAME="SLAI 算力面板"
MIN_MACOS="13.0"
ARCHS="${ARCHS:-arm64 x86_64}"

die() {
    echo "build.sh: $*" >&2
    exit 1
}

[ "$(uname -s)" = "Darwin" ] || die "只能在 macOS 上构建。"
command -v xcrun >/dev/null 2>&1 || die "缺少 Xcode 命令行工具，请先运行 xcode-select --install"
SWIFTC="$(xcrun --find swiftc 2>/dev/null)" || die "找不到 swiftc，请先运行 xcode-select --install"
SDK="$(xcrun --sdk macosx --show-sdk-path 2>/dev/null)" || die "找不到 macOS SDK"
for tool in sips iconutil codesign plutil lipo rsync; do
    command -v "$tool" >/dev/null 2>&1 || die "缺少 $tool"
done

EMBLEM="$MACOS_DIR/assets/slai-emblem.png"
[ -f "$EMBLEM" ] || die "缺少学院标识 $EMBLEM"

VERSION="$(sed -n 's/^__version__[[:space:]]*=[[:space:]]*["'\'']\([^"'\'']*\)["'\''].*/\1/p' "$ROOT/scpanel/__init__.py" | head -n 1)"
[ -n "$VERSION" ] || die "无法从 scpanel/__init__.py 读取版本号"

# Work in a private temporary directory. Folders synced by iCloud (such as Desktop and
# Documents) attach Finder information to any *.app folder, which codesign rejects, so the
# bundle is assembled and signed here and only the finished app is copied into dist/.
BUILD_DIR="$(mktemp -d "${TMPDIR:-/tmp}/scpanel-build.XXXXXX")"
cleanup() {
    rm -rf "$BUILD_DIR"
}
trap cleanup EXIT

# The command line tools ship libswiftCompatibilityPacks.a without an x86_64 slice; the
# linker skips it with a warning that does not affect this program, so that line is dropped.
swift_compile() {
    local status=0
    "$SWIFTC" "$@" 2> "$BUILD_DIR/swiftc.log" || status=$?
    grep -v "libswiftCompatibilityPacks.a': fat file missing arch" "$BUILD_DIR/swiftc.log" >&2 || true
    return "$status"
}

echo "==> 编译 ${EXEC_NAME} ${VERSION}（${ARCHS}）"
slices=()
for arch in $ARCHS; do
    swift_compile -O -swift-version 5 -sdk "$SDK" -target "$arch-apple-macos$MIN_MACOS" \
        -framework AppKit -framework PDFKit -framework WebKit -framework ServiceManagement -framework UserNotifications \
        -o "$BUILD_DIR/$EXEC_NAME-$arch" "$MACOS_DIR/main.swift"
    slices+=("$BUILD_DIR/$EXEC_NAME-$arch")
done
[ "${#slices[@]}" -gt 0 ] || die "ARCHS 为空"
lipo -create -output "$BUILD_DIR/$EXEC_NAME" "${slices[@]}"

echo "==> 生成图标"
swift_compile -O -swift-version 5 -sdk "$SDK" -o "$BUILD_DIR/make_icon" "$MACOS_DIR/make_icon.swift"
mkdir -p "$BUILD_DIR/status"
"$BUILD_DIR/make_icon" "$EMBLEM" "$BUILD_DIR/icon_1024.png" "$BUILD_DIR/status"
ICONSET="$BUILD_DIR/AppIcon.iconset"
mkdir -p "$ICONSET"
for size in 16 32 128 256 512; do
    double=$((size * 2))
    sips -z "$size" "$size" "$BUILD_DIR/icon_1024.png" --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
    sips -z "$double" "$double" "$BUILD_DIR/icon_1024.png" --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns -o "$BUILD_DIR/AppIcon.icns" "$ICONSET"

echo "==> 组装 $APP_NAME.app"
STAGE="$BUILD_DIR/stage/$APP_NAME.app"
CONTENTS="$STAGE/Contents"
mkdir -p "$CONTENTS/MacOS" "$CONTENTS/Resources/backend" "$CONTENTS/Resources/zh-Hans.lproj"
cp "$BUILD_DIR/$EXEC_NAME" "$CONTENTS/MacOS/$EXEC_NAME"
chmod 755 "$CONTENTS/MacOS/$EXEC_NAME"
cp "$BUILD_DIR/AppIcon.icns" "$CONTENTS/Resources/AppIcon.icns"
cp "$BUILD_DIR/status/StatusIcon.png" "$BUILD_DIR/status/StatusIcon@2x.png" "$CONTENTS/Resources/"
rsync -a \
    --exclude '__pycache__' --exclude '*.pyc' --exclude '*.pyo' \
    --exclude '.DS_Store' --exclude '._*' \
    "$ROOT/scpanel/" "$CONTENTS/Resources/backend/scpanel/"
if [ -f "$ROOT/LICENSE" ]; then
    cp "$ROOT/LICENSE" "$CONTENTS/Resources/LICENSE"
fi
printf 'APPL????' > "$CONTENTS/PkgInfo"

cat > "$CONTENTS/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>zh-Hans</string>
    <key>CFBundleDisplayName</key>
    <string>$DISPLAY_NAME</string>
    <key>CFBundleExecutable</key>
    <string>$EXEC_NAME</string>
    <key>CFBundleIconFile</key>
    <string>AppIcon</string>
    <key>CFBundleIdentifier</key>
    <string>$BUNDLE_ID</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleLocalizations</key>
    <array>
        <string>zh-Hans</string>
    </array>
    <key>CFBundleName</key>
    <string>$APP_NAME</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>$VERSION</string>
    <key>CFBundleVersion</key>
    <string>$VERSION</string>
    <key>LSApplicationCategoryType</key>
    <string>public.app-category.developer-tools</string>
    <key>LSHasLocalizedDisplayName</key>
    <true/>
    <key>LSMinimumSystemVersion</key>
    <string>$MIN_MACOS</string>
    <key>NSAppTransportSecurity</key>
    <dict>
        <key>NSAllowsLocalNetworking</key>
        <true/>
    </dict>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSHumanReadableCopyright</key>
    <string>MIT License</string>
    <key>NSSupportsAutomaticTermination</key>
    <false/>
    <key>NSSupportsSuddenTermination</key>
    <false/>
</dict>
</plist>
PLIST
plutil -lint "$CONTENTS/Info.plist" >/dev/null

# Localised names for Finder, Launchpad and the menu bar.
cat > "$CONTENTS/Resources/zh-Hans.lproj/InfoPlist.strings" <<STRINGS
"CFBundleDisplayName" = "$DISPLAY_NAME";
"CFBundleName" = "$DISPLAY_NAME";
STRINGS
plutil -lint "$CONTENTS/Resources/zh-Hans.lproj/InfoPlist.strings" >/dev/null

echo "==> 签名（ad hoc）"
xattr -cr "$STAGE"
codesign --force --deep -s - "$STAGE"
codesign --verify --deep --strict "$STAGE"

mkdir -p "$DIST_DIR"
rm -rf "$APP"
# The signature lives in the bundle's files, so extended attributes are not copied.
ditto --norsrc --noextattr "$STAGE" "$APP"

echo "完成：$APP"
