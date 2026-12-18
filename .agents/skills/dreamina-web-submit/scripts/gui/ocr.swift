import Foundation
import Vision
import AppKit

// usage: ocr <png> [scale(px per pt, default 2)] [substring-filter]
// output: cx_pt \t cy_pt \t w_pt \t h_pt \t confidence \t text
let args = CommandLine.arguments
guard args.count >= 2 else { exit(2) }
let url = URL(fileURLWithPath: args[1])
let scale = args.count >= 3 ? (Double(args[2]) ?? 2.0) : 2.0
let filter = args.count >= 4 ? args[3].lowercased() : nil

guard let img = NSImage(contentsOf: url), let tiff = img.tiffRepresentation,
      let rep = NSBitmapImageRep(data: tiff), let cg = rep.cgImage else { exit(1) }
let w = Double(cg.width), h = Double(cg.height)

let req = VNRecognizeTextRequest()
req.recognitionLevel = .accurate
req.recognitionLanguages = ["zh-Hans", "en-US"]
req.usesLanguageCorrection = false
let handler = VNImageRequestHandler(cgImage: cg, options: [:])
try handler.perform([req])

for obs in req.results ?? [] {
    guard let cand = obs.topCandidates(1).first else { continue }
    let s = cand.string
    if let f = filter, !s.lowercased().contains(f) { continue }
    let bb = obs.boundingBox
    let cx = (bb.origin.x + bb.width / 2) * w / scale
    let cy = (1 - (bb.origin.y + bb.height / 2)) * h / scale
    let tw = bb.width * w / scale
    let th = bb.height * h / scale
    print(String(format: "%.1f\t%.1f\t%.1f\t%.1f\t%.2f\t%@", cx, cy, tw, th, cand.confidence, s))
}
