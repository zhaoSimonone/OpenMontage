import CoreGraphics
import Foundation
import ApplicationServices

// drag x1 y1 x2 y2 [steps] [durMs]
let args = CommandLine.arguments
let x1 = Double(args[1])!, y1 = Double(args[2])!
let x2 = Double(args[3])!, y2 = Double(args[4])!
let steps = args.count > 5 ? Int(args[5])! : 24
let durMs = args.count > 6 ? Int(args[6])! : 500
let trusted = AXIsProcessTrusted()
FileHandle.standardError.write("trusted=\(trusted)\n".data(using: .utf8)!)
let src = CGEventSource(stateID: .hidSystemState)
CGWarpMouseCursorPosition(CGPoint(x: x1, y: y1))
usleep(150000)
CGEvent(mouseEventSource: src, mouseType: .mouseMoved, mouseCursorPosition: CGPoint(x: x1, y: y1), mouseButton: .left)?.post(tap: .cghidEventTap)
usleep(80000)
CGEvent(mouseEventSource: src, mouseType: .leftMouseDown, mouseCursorPosition: CGPoint(x: x1, y: y1), mouseButton: .left)?.post(tap: .cghidEventTap)
usleep(90000)
let pause = useconds_t(durMs * 1000 / max(steps, 1))
for i in 1...steps {
    let t = Double(i) / Double(steps)
    let p = CGPoint(x: x1 + (x2 - x1) * t, y: y1 + (y2 - y1) * t)
    CGEvent(mouseEventSource: src, mouseType: .leftMouseDragged, mouseCursorPosition: p, mouseButton: .left)?.post(tap: .cghidEventTap)
    usleep(pause)
}
usleep(120000)
CGEvent(mouseEventSource: src, mouseType: .leftMouseUp, mouseCursorPosition: CGPoint(x: x2, y: y2), mouseButton: .left)?.post(tap: .cghidEventTap)
print("dragged \(x1),\(y1) -> \(x2),\(y2)")
