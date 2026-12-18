import CoreGraphics
import Foundation
import ApplicationServices

let args = CommandLine.arguments
let x = Double(args[1])!, y = Double(args[2])!
let trusted = AXIsProcessTrusted()
FileHandle.standardError.write("trusted=\(trusted)\n".data(using: .utf8)!)
let pt = CGPoint(x: x, y: y)
CGWarpMouseCursorPosition(pt)
usleep(150000)
let src = CGEventSource(stateID: .hidSystemState)
let down = CGEvent(mouseEventSource: src, mouseType: .mouseMoved, mouseCursorPosition: pt, mouseButton: .left)
down?.post(tap: .cghidEventTap)
usleep(120000)
let md = CGEvent(mouseEventSource: src, mouseType: .leftMouseDown, mouseCursorPosition: pt, mouseButton: .left)
md?.post(tap: .cghidEventTap)
usleep(90000)
let mu = CGEvent(mouseEventSource: src, mouseType: .leftMouseUp, mouseCursorPosition: pt, mouseButton: .left)
mu?.post(tap: .cghidEventTap)
print("clicked \(x),\(y)")
