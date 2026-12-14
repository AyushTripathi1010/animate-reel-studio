// Apple AUSoundIsolation (voice isolation) as an offline command line filter.
//
// Build:  swiftc -O tools/iso/iso.swift -o tools/iso/iso      (setup.sh step "iso" does this)
// Usage:  iso in.wav out.wav [mix 0-100]
//
// The output keeps the input's sample rate and channel count. It is LONGER than the input:
// it starts with the unit's processing latency (about 56 ms) and ends with a short tail, so the
// caller must line it up with the input (workers/clean_audio.py does this by cross-correlation).
// Prints "LATENCY <seconds>" (what the unit reports) and "DONE <seconds>" on stdout; errors go to
// stderr with a non-zero exit code.
import AVFoundation
import AudioToolbox
import Foundation

func fail(_ msg: String, _ code: Int32 = 1) -> Never {
  FileHandle.standardError.write(("ERROR " + msg + "\n").data(using: .utf8)!)
  exit(code)
}

let args = CommandLine.arguments
if args.count < 3 { fail("usage: iso in.wav out.wav [mix 0-100]", 2) }
let inURL = URL(fileURLWithPath: args[1])
let outURL = URL(fileURLWithPath: args[2])
guard let mix = Float(args.count > 3 ? args[3] : "100"), mix >= 0, mix <= 100 else {
  fail("mix must be a number from 0 to 100", 2)
}

do {
  let inFile = try AVAudioFile(forReading: inURL)
  let fmt = inFile.processingFormat
  let engine = AVAudioEngine()
  let player = AVAudioPlayerNode()
  let desc = AudioComponentDescription(
    componentType: kAudioUnitType_Effect, componentSubType: 0x766f6973 /* 'vois' */,
    componentManufacturer: kAudioUnitManufacturer_Apple, componentFlags: 0, componentFlagsMask: 0)
  let iso = AVAudioUnitEffect(audioComponentDescription: desc)
  engine.attach(player)
  engine.attach(iso)
  engine.connect(player, to: iso, format: fmt)
  engine.connect(iso, to: engine.mainMixerNode, format: fmt)
  var mixSet = false
  if let tree = iso.auAudioUnit.parameterTree {
    for p in tree.allParameters where p.displayName.lowercased().contains("mix") {
      p.value = min(max(mix, p.minValue), p.maxValue)
      mixSet = true
    }
  }
  if !mixSet && mix < 100 { FileHandle.standardError.write("warning: no mix parameter found\n".data(using: .utf8)!) }
  try engine.enableManualRenderingMode(.offline, format: fmt, maximumFrameCount: 4096)
  try engine.start()
  player.scheduleFile(inFile, at: nil)
  player.play()
  let latency = iso.auAudioUnit.latency
  print("LATENCY \(latency)")
  let pad = AVAudioFramePosition((latency + 0.5) * fmt.sampleRate)
  let total = inFile.length + pad
  let out = try AVAudioFile(forWriting: outURL, settings: fmt.settings)
  guard let buf = AVAudioPCMBuffer(pcmFormat: engine.manualRenderingFormat,
                                   frameCapacity: engine.manualRenderingMaximumFrameCount) else {
    fail("could not allocate an audio buffer")
  }
  let t0 = Date()
  var stalls = 0
  while engine.manualRenderingSampleTime < total {
    let n = min(AVAudioFrameCount(total - engine.manualRenderingSampleTime), buf.frameCapacity)
    let st = try engine.renderOffline(n, to: buf)
    if st == .success {
      try out.write(from: buf)
      stalls = 0
    } else if st == .insufficientDataFromInputNode || st == .cannotDoInCurrentContext {
      stalls += 1
      if stalls > 2000 { fail("the voice isolation unit stopped producing audio") }
      continue
    } else {
      fail("render failed with status \(st.rawValue)")
    }
  }
  engine.stop()
  print("DONE \(Date().timeIntervalSince(t0))")
} catch {
  fail("\(error.localizedDescription)")
}
