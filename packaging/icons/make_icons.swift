// Draws the Windows and Linux icons from the institute emblem (macOS only, run by make_icons.sh).
// Usage: make_icons <emblem.png> <out_dir>
//   app_1024.png          app icon: the emblem on a white rounded square that fills the canvas
//   tray_1024.png         tray icon: the emblem alone on a transparent canvas
//   tray-alert_1024.png   the same with an orange dot (alerts)
//   tray-error_1024.png   the emblem in grey (backend or data source error)

import CoreGraphics
import Foundation
import ImageIO

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(Data(("make_icons: " + message + "\n").utf8))
    exit(1)
}

guard CommandLine.arguments.count == 3 else {
    FileHandle.standardError.write(Data("usage: make_icons <emblem.png> <out_dir>\n".utf8))
    exit(2)
}

guard let space = CGColorSpace(name: CGColorSpace.sRGB) else { fail("no sRGB colour space") }

func rgb(_ hex: UInt32, _ alpha: CGFloat = 1) -> CGColor {
    let r = CGFloat((hex >> 16) & 0xFF) / 255
    let g = CGFloat((hex >> 8) & 0xFF) / 255
    let b = CGFloat(hex & 0xFF) / 255
    return CGColor(colorSpace: space, components: [r, g, b, alpha])!
}

func context(_ size: Int) -> CGContext {
    guard let ctx = CGContext(data: nil, width: size, height: size, bitsPerComponent: 8, bytesPerRow: 0,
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
let out = CommandLine.arguments[2]
let canvas = 1024

// App icon. Windows and Linux icons have no shadow margin, so the white square fills the canvas.
do {
    let ctx = context(canvas)
    let body = CGRect(x: 16, y: 16, width: 992, height: 992)
    let path = CGPath(roundedRect: body, cornerWidth: 200, cornerHeight: 200, transform: nil)
    ctx.saveGState()
    ctx.addPath(path)
    ctx.clip()
    let background = CGGradient(colorsSpace: space, colors: [rgb(0xFFFFFF), rgb(0xF1F2F6)] as CFArray,
                                locations: [0, 1])!
    ctx.drawLinearGradient(background, start: CGPoint(x: 512, y: 1008), end: CGPoint(x: 512, y: 16), options: [])
    ctx.restoreGState()
    ctx.draw(emblem, in: fit(emblemSize, in: CGRect(x: 512 - 380, y: 512 - 350 + 10, width: 760, height: 700)))
    ctx.addPath(CGPath(roundedRect: body.insetBy(dx: 6, dy: 6), cornerWidth: 194, cornerHeight: 194, transform: nil))
    ctx.setStrokeColor(rgb(0x000000, 0.16))
    ctx.setLineWidth(12)
    ctx.strokePath()
    write(ctx, out + "/app_1024.png")
}

// Tray icons: the emblem fills most of the canvas, so it stays legible at 16 px.
let trayRect = fit(emblemSize, in: CGRect(x: 24, y: 40, width: 976, height: 944))

do {
    let ctx = context(canvas)
    ctx.draw(emblem, in: trayRect)
    write(ctx, out + "/tray_1024.png")
}

do {
    let ctx = context(canvas)
    ctx.draw(emblem, in: trayRect)
    // Orange dot with a white ring in the upper right, where the emblem leaves room.
    let dot = CGRect(x: 504, y: 504, width: 520, height: 520)
    ctx.setFillColor(rgb(0xFFFFFF))
    ctx.fillEllipse(in: dot)
    ctx.setFillColor(rgb(0xF59E0B))
    ctx.fillEllipse(in: dot.insetBy(dx: 60, dy: 60))
    write(ctx, out + "/tray-alert_1024.png")
}

do {
    let ctx = context(canvas)
    ctx.draw(emblem, in: trayRect)
    // Keep the emblem's coverage, paint it grey.
    ctx.setBlendMode(.sourceIn)
    ctx.setFillColor(rgb(0x8A8F98))
    ctx.fill(CGRect(x: 0, y: 0, width: canvas, height: canvas))
    write(ctx, out + "/tray-error_1024.png")
}
