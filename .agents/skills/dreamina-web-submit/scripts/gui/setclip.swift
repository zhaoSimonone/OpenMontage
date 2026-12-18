import AppKit
import Foundation
let args = CommandLine.arguments
let data = try! Data(contentsOf: URL(fileURLWithPath: args[1]))
let str = String(data: data, encoding: .utf8)!
let pb = NSPasteboard.general
pb.clearContents()
pb.setString(str, forType: .string)
print("clipboard set, chars=\(str.count)")
