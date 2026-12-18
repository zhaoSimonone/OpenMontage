import CoreGraphics
import Foundation
let args = CommandLine.arguments
let x = Double(args[1])!, y = Double(args[2])!
let pt = CGPoint(x: x, y: y)
CGWarpMouseCursorPosition(pt)
usleep(150000)
let src = CGEventSource(stateID: .hidSystemState)
CGEvent(mouseEventSource: src, mouseType: .mouseMoved, mouseCursorPosition: pt, mouseButton: .left)?.post(tap: .cghidEventTap)
usleep(80000)
for i in 1...2 {
    let md = CGEvent(mouseEventSource: src, mouseType: .leftMouseDown, mouseCursorPosition: pt, mouseButton: .left)
    md?.setIntegerValueField(.mouseEventClickState, value: Int64(i))
    md?.post(tap: .cghidEventTap)
    usleep(60000)
    let mu = CGEvent(mouseEventSource: src, mouseType: .leftMouseUp, mouseCursorPosition: pt, mouseButton: .left)
    mu?.setIntegerValueField(.mouseEventClickState, value: Int64(i))
    mu?.post(tap: .cghidEventTap)
    usleep(80000)
}
print("dclicked \(x),\(y)")
