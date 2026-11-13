import Foundation
import AVFoundation

public final class AudioEngine {
    private let audioEngine = AVAudioEngine()
    public var onAudioChunk: ((Data) -> Void)?

    public init() {}

    public func start() {
        let inputNode = audioEngine.inputNode
        let format = inputNode.outputFormat(forBus: 0)

        // Target: 48 kHz stereo 16-bit PCM
        inputNode.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buffer, _ in
            guard let self = self else { return }
            if let channelData = buffer.floatChannelData {
                let frameLength = Int(buffer.frameLength)
                var pcm16 = Data(count: frameLength * 2 * 2) // 2 channels, 2 bytes per sample
                pcm16.withUnsafeMutableBytes { ptr in
                    let out = ptr.bindMemory(to: Int16.self)
                    let left = channelData[0]
                    let right = buffer.format.channelCount > 1 ? channelData[1] : left
                    for i in 0..<frameLength {
                        out[i * 2] = Int16(max(-1.0, min(1.0, left[i])) * 32767.0)
                        out[i * 2 + 1] = Int16(max(-1.0, min(1.0, right[i])) * 32767.0)
                    }
                }
                self.onAudioChunk?(pcm16)
            }
        }

        try? audioEngine.start()
    }

    public func stop() {
        audioEngine.stop()
        audioEngine.inputNode.removeTap(onBus: 0)
    }
}
