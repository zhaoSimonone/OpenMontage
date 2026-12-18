import CoreGraphics
import Foundation
// scroll2 x y dy dx  (wheel1=vertical, wheel2=horizontal)
let args = CommandLine.arguments
let x = Double(args[1])!, y = Double(args[2])!
let dy = Int32(args[3])!
let dx = args.count > 4 ? Int32(args[4])! : 0
CGWarpMouseCursorPosition(CGPoint(x: x, y: y))
usleep(150000)
let src = CGEventSource(stateID: .hidSystemState)
CGEvent(mouseEventSource: src, mouseType: .mouseMoved, mouseCursorPosition: CGPoint(x: x, y: y), mouseButton: .left)?.post(tap: .cghidEventTap)
usleep(80000)
if let e = CGEvent(scrollWheelEvent2Source: src, units: .line, wheelCount: 2, wheel1: dy, wheel2: dx, wheel3: 0) {
    e.post(tap: .cghidEventTap)
}
print("scroll2 dy=\(dy) dx=\(dx) at \(x),\(y)")
