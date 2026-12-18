import CoreGraphics
import Foundation
let args = CommandLine.arguments
let x = Double(args[1])!, y = Double(args[2])!
let pt = CGPoint(x: x, y: y)
CGWarpMouseCursorPosition(pt)
usleep(150000)
let src = CGEventSource(stateID: .hidSystemState)
CGEvent(mouseEventSource: src, mouseType: .mouseMoved, mouseCursorPosition: pt, mouseButton: .right)?.post(tap: .cghidEventTap)
usleep(120000)
CGEvent(mouseEventSource: src, mouseType: .rightMouseDown, mouseCursorPosition: pt, mouseButton: .right)?.post(tap: .cghidEventTap)
usleep(90000)
CGEvent(mouseEventSource: src, mouseType: .rightMouseUp, mouseCursorPosition: pt, mouseButton: .right)?.post(tap: .cghidEventTap)
print("rclicked \(x),\(y)")
