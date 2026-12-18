import CoreGraphics
import Foundation
let args = CommandLine.arguments
let x = Double(args[1])!, y = Double(args[2])!
let dy = Int32(args[3])!
CGWarpMouseCursorPosition(CGPoint(x: x, y: y))
usleep(150000)
let src = CGEventSource(stateID: .hidSystemState)
let mv = CGEvent(mouseEventSource: src, mouseType: .mouseMoved, mouseCursorPosition: CGPoint(x: x, y: y), mouseButton: .left)
mv?.post(tap: .cghidEventTap)
usleep(80000)
if let e = CGEvent(scrollWheelEvent2Source: src, units: .line, wheelCount: 1, wheel1: dy, wheel2: 0, wheel3: 0) {
    e.post(tap: .cghidEventTap)
}
print("scroll \(dy) at \(x),\(y)")
