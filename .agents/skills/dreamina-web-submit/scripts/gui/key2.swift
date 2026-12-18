import CoreGraphics
import Foundation
let args = CommandLine.arguments
let code = CGKeyCode(UInt16(args[1])!)
var flags: CGEventFlags = []
if args.count > 2 {
    for f in args[2].split(separator: ",") {
        switch f {
        case "cmd": flags.insert(.maskCommand)
        case "shift": flags.insert(.maskShift)
        case "alt": flags.insert(.maskAlternate)
        case "ctrl": flags.insert(.maskControl)
        default: break
        }
    }
}
let src = CGEventSource(stateID: .hidSystemState)
let kd = CGEvent(keyboardEventSource: src, virtualKey: code, keyDown: true)
kd?.flags = flags
kd?.post(tap: .cghidEventTap)
usleep(60000)
let ku = CGEvent(keyboardEventSource: src, virtualKey: code, keyDown: false)
ku?.flags = flags
ku?.post(tap: .cghidEventTap)
print("key \(code) flags=\(flags.rawValue)")
