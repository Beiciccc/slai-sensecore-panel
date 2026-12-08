// Draws the application icon and the menu bar icon from the institute emblem.
// Usage: make_icon <emblem.png> <icon_1024.png> <status_dir>
//   icon_1024.png   1024 x 1024 app icon: the emblem on a white rounded square
//   status_dir      StatusIcon.png and StatusIcon@2x.png, black silhouettes for a template image
// build.sh turns the 1024 PNG into AppIcon.icns with sips and iconutil.

import CoreGraphics
import Foundation
import ImageIO

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data(("make_icon: " + message + "\n").utf8))
    exit(1)
}

guard CommandLine.arguments.count == 4 else {
    FileHandle.standardError.write(Data("usage: make_icon <emblem.png> <icon_1024.png> <status_dir>\n".utf8))
    exit(2)
}

guard let space = CGColorSpace(name: CGColorSpace.sRGB) else { fail("no sRGB colour space") }

func rgb(_ hex: UInt32, _ alpha: CGFloat = 1) -> CGColor {
    let r = CGFloat((hex >> 16) & 0xFF) / 255
    let g = CGFloat((hex >> 8) & 0xFF) / 255
    let b = CGFloat(hex & 0xFF) / 255
    return CGColor(colorSpace: space, components: [r, g, b, alpha])!
}

func roundedRect(_ rect: CGRect, _ radius: CGFloat) -> CGPath {
    return CGPath(roundedRect: rect, cornerWidth: radius, cornerHeight: radius, transform: nil)
}

func context(_ width: Int, _ height: Int) -> CGContext {
    guard let ctx = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
                              space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
    else { fail("cannot create a drawing context") }
    ctx.setShouldAntialias(true)
    ctx.interpolationQuality = .high
    return ctx
}

func write(_ ctx: CGContext, _ path: String) {
    guard let image = ctx.makeImage() else { fail("cannot render \(path)") }
    let url = URL(fileURLWithPath: path)
    guard let dest = CGImageDestinationCreateWithURL(url as CFURL, "public.png" as CFString, 1, nil) else {
        fail("cannot write \(path)")
    }
    CGImageDestinationAddImage(dest, image, nil)
    guard CGImageDestinationFinalize(dest) else { fail("cannot write \(path)") }
}

/// The largest rectangle with the emblem's aspect ratio that fits in `box`, centred in it.
func fit(_ size: CGSize, in box: CGRect) -> CGRect {
    let scale = min(box.width / size.width, box.height / size.height)
    let w = size.width * scale
    let h = size.height * scale
    return CGRect(x: box.midX - w / 2, y: box.midY - h / 2, width: w, height: h)
}

let emblemURL = URL(fileURLWithPath: CommandLine.arguments[1])
guard let source = CGImageSourceCreateWithURL(emblemURL as CFURL, nil),
      let emblem = CGImageSourceCreateImageAtIndex(source, 0, nil)
else { fail("cannot read \(emblemURL.path)") }
let emblemSize = CGSize(width: emblem.width, height: emblem.height)

// App icon. The body follows the macOS icon grid: an 824 px square centred on the 1024 px canvas.
let canvas = 1024
let ctx = context(canvas, canvas)
let body = CGRect(x: 100, y: 100, width: 824, height: 824)
let bodyPath = roundedRect(body, 185)

// Drop shadow under the body.
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -10), blur: 26, color: rgb(0x000000, 0.28))
ctx.addPath(bodyPath)
ctx.setFillColor(rgb(0xFFFFFF))
ctx.fillPath()
ctx.restoreGState()

// White background with a faint cool tint towards the bottom.
ctx.saveGState()
ctx.addPath(bodyPath)
ctx.clip()
let background = CGGradient(colorsSpace: space, colors: [rgb(0xFFFFFF), rgb(0xF1F2F6)] as CFArray,
                            locations: [0, 1])!
ctx.drawLinearGradient(background, start: CGPoint(x: 512, y: 924), end: CGPoint(x: 512, y: 100), options: [])
ctx.restoreGState()

// The emblem, with a soft shadow so it sits on the white body. It is raised a little above the
// geometric centre, which reads as centred.
let emblemRect = fit(emblemSize, in: CGRect(x: 512 - 290, y: 512 - 270 + 8, width: 580, height: 540))
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -8), blur: 22, color: rgb(0x7A1F4F, 0.22))
ctx.draw(emblem, in: emblemRect)
ctx.restoreGState()

// Thin border so the white body stays visible on light backgrounds.
ctx.addPath(roundedRect(body.insetBy(dx: 1.5, dy: 1.5), 183.5))
ctx.setStrokeColor(rgb(0x000000, 0.10))
ctx.setLineWidth(3)
ctx.strokePath()

write(ctx, CommandLine.arguments[2])

// Menu bar icon: the emblem's outline in black. AppKit treats it as a template image and tints it
// for the menu bar's appearance. 18 pt high, as tall as the other menu bar icons.
let statusDir = CommandLine.arguments[3]
for (scale, suffix) in [(1, ""), (2, "@2x")] {
    let height = 18 * scale
    let width = Int((CGFloat(height) * emblemSize.width / emblemSize.height).rounded(.up))
    let s = context(width, height)
    let rect = fit(emblemSize, in: CGRect(x: 0, y: 0, width: width, height: height))
    s.draw(emblem, in: rect)
    // Keep the emblem's coverage and replace its colours with black.
    s.setBlendMode(.sourceIn)
    s.setFillColor(rgb(0x000000))
    s.fill(CGRect(x: 0, y: 0, width: width, height: height))
    write(s, statusDir + "/StatusIcon" + suffix + ".png")
}
