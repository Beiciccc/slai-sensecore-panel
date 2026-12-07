// Draws the application icon as a 1024 x 1024 PNG: a rounded square with a small bar chart.
// Usage: make_icon <output.png>
// build.sh turns the PNG into AppIcon.icns with sips and iconutil.

import CoreGraphics
import Foundation
import ImageIO

let canvas = 1024

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data(("make_icon: " + message + "\n").utf8))
    exit(1)
}

guard CommandLine.arguments.count == 2 else {
    FileHandle.standardError.write(Data("usage: make_icon <output.png>\n".utf8))
    exit(2)
}

guard let space = CGColorSpace(name: CGColorSpace.sRGB),
      let ctx = CGContext(data: nil, width: canvas, height: canvas, bitsPerComponent: 8, bytesPerRow: 0,
                          space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
else { fail("cannot create a drawing context") }

func rgb(_ hex: UInt32, _ alpha: CGFloat = 1) -> CGColor {
    let r = CGFloat((hex >> 16) & 0xFF) / 255
    let g = CGFloat((hex >> 8) & 0xFF) / 255
    let b = CGFloat(hex & 0xFF) / 255
    return CGColor(colorSpace: space, components: [r, g, b, alpha])!
}

func roundedRect(_ rect: CGRect, _ radius: CGFloat) -> CGPath {
    return CGPath(roundedRect: rect, cornerWidth: radius, cornerHeight: radius, transform: nil)
}

ctx.setShouldAntialias(true)
ctx.interpolationQuality = .high

// The body follows the macOS icon grid: an 824 px square centred on the 1024 px canvas.
let body = CGRect(x: 100, y: 100, width: 824, height: 824)
let bodyPath = roundedRect(body, 185)

// Drop shadow under the body.
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -10), blur: 26, color: rgb(0x000000, 0.32))
ctx.addPath(bodyPath)
ctx.setFillColor(rgb(0x123A6B))
ctx.fillPath()
ctx.restoreGState()

ctx.saveGState()
ctx.addPath(bodyPath)
ctx.clip()

// Background: deep blue at the top fading to teal at the bottom.
let background = CGGradient(colorsSpace: space, colors: [rgb(0x2457C5), rgb(0x0E7C86)] as CFArray,
                            locations: [0, 1])!
ctx.drawLinearGradient(background, start: CGPoint(x: 300, y: 924), end: CGPoint(x: 724, y: 100), options: [])

// Soft light across the upper half.
let sheen = CGGradient(colorsSpace: space, colors: [rgb(0xFFFFFF, 0.16), rgb(0xFFFFFF, 0)] as CFArray,
                       locations: [0, 1])!
ctx.drawLinearGradient(sheen, start: CGPoint(x: 512, y: 924), end: CGPoint(x: 512, y: 520), options: [])

// Faint horizontal grid lines.
ctx.setStrokeColor(rgb(0xFFFFFF, 0.13))
ctx.setLineWidth(6)
ctx.setLineCap(.round)
for y in [420, 560, 700] {
    ctx.move(to: CGPoint(x: 206, y: y))
    ctx.addLine(to: CGPoint(x: 818, y: y))
}
ctx.strokePath()

// Bars: four white bars and a highlighted one for jobs that are running now.
let baseline: CGFloat = 262
let barWidth: CGFloat = 92
let gap: CGFloat = 38
let heights: [CGFloat] = [176, 300, 236, 404, 520]
let totalWidth = CGFloat(heights.count) * barWidth + CGFloat(heights.count - 1) * gap
var x = (CGFloat(canvas) - totalWidth) / 2
for (index, height) in heights.enumerated() {
    let bar = CGRect(x: x, y: baseline, width: barWidth, height: height)
    let last = index == heights.count - 1
    ctx.saveGState()
    ctx.setShadow(offset: CGSize(width: 0, height: -6), blur: 14, color: rgb(0x06203F, 0.30))
    ctx.addPath(roundedRect(bar, 24))
    ctx.setFillColor(last ? rgb(0xFFC53D) : rgb(0xFFFFFF, 0.94))
    ctx.fillPath()
    ctx.restoreGState()
    x += barWidth + gap
}

// Baseline under the bars.
ctx.addPath(roundedRect(CGRect(x: 196, y: 226, width: 632, height: 16), 8))
ctx.setFillColor(rgb(0xFFFFFF, 0.88))
ctx.fillPath()

// Live indicator in the upper left corner.
let dot = CGRect(x: 214, y: 742, width: 74, height: 74)
ctx.setFillColor(rgb(0xFFFFFF, 0.95))
ctx.fillEllipse(in: dot.insetBy(dx: -10, dy: -10))
ctx.setFillColor(rgb(0x22C55E))
ctx.fillEllipse(in: dot)

ctx.restoreGState()

// Thin inner border so the edge stays visible on light and dark backgrounds.
ctx.addPath(roundedRect(body.insetBy(dx: 2, dy: 2), 183))
ctx.setStrokeColor(rgb(0xFFFFFF, 0.18))
ctx.setLineWidth(4)
ctx.strokePath()

guard let image = ctx.makeImage() else { fail("cannot render the image") }
let url = URL(fileURLWithPath: CommandLine.arguments[1])
guard let dest = CGImageDestinationCreateWithURL(url as CFURL, "public.png" as CFString, 1, nil) else {
    fail("cannot write \(url.path)")
}
CGImageDestinationAddImage(dest, image, nil)
guard CGImageDestinationFinalize(dest) else { fail("cannot write \(url.path)") }
