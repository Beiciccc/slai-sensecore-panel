#!/bin/bash
# Regenerate the Windows and Linux icons in scpanel/desktop/icons/ from macos/assets/slai-emblem.png.
# Needs macOS (swiftc, sips). The results are committed, so builds on other systems do not run this.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
HERE="$ROOT/packaging/icons"
OUT="$ROOT/scpanel/desktop/icons"
EMBLEM="$ROOT/macos/assets/slai-emblem.png"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/scpanel-icons.XXXXXX")"
trap 'rm -rf "$WORK"' EXIT

[ "$(uname -s)" = "Darwin" ] || { echo "make_icons.sh: 只能在 macOS 上运行" >&2; exit 1; }
mkdir -p "$OUT"

xcrun swiftc -O -swift-version 5 -o "$WORK/make_icons" "$HERE/make_icons.swift" 2> "$WORK/swiftc.log" \
    || { cat "$WORK/swiftc.log" >&2; exit 1; }
"$WORK/make_icons" "$EMBLEM" "$WORK"

resize() {  # resize <src> <size> <dst>
    sips -z "$2" "$2" "$1" --out "$3" >/dev/null
}

# App icon: .ico for Windows, PNGs for the Linux icon theme.
ico_inputs=()
for size in 16 20 24 32 40 48 64 128 256; do
    resize "$WORK/app_1024.png" "$size" "$WORK/app_$size.png"
    ico_inputs+=("$WORK/app_$size.png")
done
python3 "$HERE/pack_ico.py" "$OUT/app.ico" "${ico_inputs[@]}"
for size in 48 128 256 512; do
    resize "$WORK/app_1024.png" "$size" "$OUT/app-$size.png"
done

# Tray icons: .ico for the Windows notification area, 64 px PNGs for Linux indicators.
for name in tray tray-alert tray-error; do
    ico_inputs=()
    for size in 16 20 24 32 40 48 64; do
        resize "$WORK/${name}_1024.png" "$size" "$WORK/${name}_$size.png"
        ico_inputs+=("$WORK/${name}_$size.png")
    done
    python3 "$HERE/pack_ico.py" "$OUT/$name.ico" "${ico_inputs[@]}"
    cp "$WORK/${name}_64.png" "$OUT/$name.png"
done

# sips copies colour-profile and EXIF metadata; keep only the image chunks.
python3 - "$OUT" <<'PY'
import os, struct, sys
KEEP = {b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND", b"sRGB", b"gAMA"}
for name in sorted(os.listdir(sys.argv[1])):
    if not name.endswith(".png"):
        continue
    path = os.path.join(sys.argv[1], name)
    data = open(path, "rb").read()
    out, i = [data[:8]], 8
    while i < len(data):
        n, t = struct.unpack(">I4s", data[i:i + 8])
        if t in KEEP:
            out.append(data[i:i + 12 + n])
        i += 12 + n
    open(path, "wb").write(b"".join(out))
PY
echo "完成：$OUT"
ls -la "$OUT"
