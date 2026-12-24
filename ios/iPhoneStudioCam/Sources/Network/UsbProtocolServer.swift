import Foundation
import Combine
import Network
import CoreMedia

public final class UsbProtocolServer: ObservableObject {
    @Published public var isClientConnected: Bool = false

    private var listener: NWListener?
    private var connection: NWConnection?
    private let queue = DispatchQueue(label: "com.studio.usb.server", qos: .userInteractive)
    private var rxBuffer = Data()

    private var encoder: VideoEncoder?
    private var audio: AudioEngine?
    private weak var camera: CameraEngine?

    // Wire constants matching engine/webcam_core.py byte-for-byte
    private let opPing: UInt8 = 0x03
    private let opPong: UInt8 = 0x04
    private let opAudio: UInt8 = 0x07
    private let opVideo: UInt8 = 0x08
    private let opClock: UInt8 = 0x09
    private let opCaps: UInt8 = 0x0A
    private let opSetFormat: UInt8 = 0x0B
    private let opButtonEvent: UInt8 = 0x10
    private let opClientInfo: UInt8 = 0x11
    private let opFocusTap: UInt8 = 0x12
    private let opFocusDist: UInt8 = 0x19
    private let opActiveCfg: UInt8 = 0x1A

    public init() {}

    public func start(camera: CameraEngine, port: UInt16 = 4699) {
        self.camera = camera
        self.encoder = VideoEncoder(
            width: camera.currentWidth,
            height: camera.currentHeight,
            codec: kCMVideoCodecType_HEVC,
            fps: Int32(camera.currentFPS),
            bitrateMbps: 25
        )
        self.audio = AudioEngine()

        camera.onVideoFrame = { [weak self] buffer in
            guard let self = self, self.isClientConnected else { return }
            self.encoder?.encode(sampleBuffer: buffer)
        }

        encoder?.onEncodedPacket = { [weak self] annexB, isKey in
            self?.sendVideoPacket(annexB, isKeyframe: isKey)
        }

        audio?.onAudioChunk = { [weak self] chunk in
            self?.sendAudioPacket(chunk)
        }

        do {
            let params = NWParameters.tcp
            params.allowLocalEndpointReuse = true
            if let tcpOptions = params.defaultProtocolStack.transportProtocol as? NWProtocolTCP.Options {
                tcpOptions.noDelay = true
            }
            listener = try NWListener(using: params, on: NWEndpoint.Port(rawValue: port)!)
            listener?.newConnectionHandler = { [weak self] conn in
                self?.handleNewConnection(conn)
            }
            listener?.start(queue: queue)
            audio?.start()
        } catch {
            print("[USB Server] Listener start failed: \(error)")
        }
    }

    private func handleNewConnection(_ conn: NWConnection) {
        connection?.cancel()
        connection = conn
        rxBuffer.removeAll(keepingCapacity: true)

        conn.stateUpdateHandler = { [weak self] state in
            switch state {
            case .ready:
                DispatchQueue.main.async { self?.isClientConnected = true }
                self?.encoder?.forceKeyframe()
                self?.sendCapabilities()
                self?.receiveNextChunk()
            case .cancelled, .failed:
                DispatchQueue.main.async { self?.isClientConnected = false }
            default:
                break
            }
        }
        conn.start(queue: queue)
    }

    private func makeHeader(opcode: UInt8, totalLength: Int) -> UInt32 {
        return (UInt32(opcode) << 24) | (UInt32(totalLength) & 0x00FFFFFF)
    }

    private func appendUInt32LE(_ data: inout Data, _ value: UInt32) {
        var v = value.littleEndian
        withUnsafeBytes(of: &v) { data.append(contentsOf: $0) }
    }

    private func appendFloatLE(_ data: inout Data, _ value: Float) {
        appendUInt32LE(&data, value.bitPattern)
    }

    private func readUInt32LE(_ data: Data, at offset: Int) -> UInt32 {
        return data.subdata(in: offset..<(offset + 4)).withUnsafeBytes {
            UInt32(littleEndian: $0.load(as: UInt32.self))
        }
    }

    private func readInt32LE(_ data: Data, at offset: Int) -> Int32 {
        return Int32(bitPattern: readUInt32LE(data, at: offset))
    }

    private func readFloatLE(_ data: Data, at offset: Int) -> Float {
        return Float(bitPattern: readUInt32LE(data, at: offset))
    }

    private func sendCapabilities() {
        let modes: [(UInt32, UInt32, Float)] = [
            (1280, 720, 60.0),
            (1920, 1080, 60.0),
            (2560, 1440, 30.0),
            (3840, 2160, 30.0),
            (3840, 2160, 60.0)
        ]
        let totalLen = 4 + 4 + 4 + (modes.count * 12)
        var pkt = Data(capacity: totalLen)
        appendUInt32LE(&pkt, makeHeader(opcode: opCaps, totalLength: totalLen))
        appendUInt32LE(&pkt, 0) // reserved matching body[0:4]
        appendUInt32LE(&pkt, UInt32(modes.count))
        for m in modes {
            appendUInt32LE(&pkt, m.0)
            appendUInt32LE(&pkt, m.1)
            appendFloatLE(&pkt, m.2)
        }
        connection?.send(content: pkt, completion: .idempotent)
    }

    private func sendVideoPacket(_ annexB: Data, isKeyframe: Bool) {
        guard let conn = connection, isClientConnected else { return }
        let totalLen = 8 + annexB.count
        var pkt = Data(capacity: totalLen)
        appendUInt32LE(&pkt, makeHeader(opcode: opVideo, totalLength: totalLen))
        appendUInt32LE(&pkt, isKeyframe ? 1 : 0) // body[0:4] flags
        pkt.append(annexB) // body[4:] starts with 00 00 00 01
        conn.send(content: pkt, completion: .idempotent)
    }

    private func sendAudioPacket(_ pcm: Data) {
        guard let conn = connection, isClientConnected else { return }
        let totalLen = 8 + pcm.count
        var pkt = Data(capacity: totalLen)
        appendUInt32LE(&pkt, makeHeader(opcode: opAudio, totalLength: totalLen))
        appendUInt32LE(&pkt, 0)
        pkt.append(pcm)
        conn.send(content: pkt, completion: .idempotent)
    }

    private func sendPong() {
        var pkt = Data(capacity: 4)
        appendUInt32LE(&pkt, makeHeader(opcode: opPong, totalLength: 4))
        connection?.send(content: pkt, completion: .idempotent)
    }

    private func receiveNextChunk() {
        connection?.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] content, _, isComplete, error in
            guard let self = self else { return }
            if let data = content, !data.isEmpty {
                self.rxBuffer.append(data)
                self.drainPackets()
            }
            if !isComplete && error == nil {
                self.receiveNextChunk()
            }
        }
    }

    private func drainPackets() {
        while rxBuffer.count >= 4 {
            let hdr = readUInt32LE(rxBuffer, at: 0)
            let opcode = UInt8((hdr >> 24) & 0xFF)
            let pktLen = Int(hdr & 0x00FFFFFF)
            if pktLen < 4 || pktLen > 65536 {
                rxBuffer.removeAll(keepingCapacity: true)
                return
            }
            if rxBuffer.count < pktLen {
                return
            }
            let packet = rxBuffer.subdata(in: 0..<pktLen)
            rxBuffer.removeSubrange(0..<pktLen)
            handlePacket(opcode: opcode, packet: packet)
        }
    }

    private func handlePacket(opcode: UInt8, packet: Data) {
        switch opcode {
        case opPing:
            sendPong()

        case opClock:
            guard packet.count >= 12 else { return }
            var reply = Data(capacity: 16)
            appendUInt32LE(&reply, makeHeader(opcode: opClock, totalLength: 16))
            reply.append(packet.subdata(in: 4..<12))
            appendUInt32LE(&reply, 0)
            connection?.send(content: reply, completion: .idempotent)

        case opSetFormat:
            guard packet.count >= 24 else { return }
            let codecId = readUInt32LE(packet, at: 8)
            let width = Int32(readUInt32LE(packet, at: 12))
            let height = Int32(readUInt32LE(packet, at: 16))
            let fpsFloat = readFloatLE(packet, at: 20)
            let fps = Int32(max(24, min(120, Int(fpsFloat.rounded()))))
            let codecType: CMVideoCodecType = (codecId == 2) ? kCMVideoCodecType_HEVC : kCMVideoCodecType_H264
            let bitrateMbps = (width >= 3840) ? 32 : 24
            camera?.applyFormat(width: width, height: height, fps: fps)
            encoder?.reconfigure(width: width, height: height, codec: codecType, fps: fps, bitrateMbps: bitrateMbps)

        case opFocusTap:
            guard packet.count >= 16 else { return }
            let nx = readFloatLE(packet, at: 4)
            let ny = readFloatLE(packet, at: 8)
            let auto = readUInt32LE(packet, at: 12) != 0
            camera?.setFocus(point: CGPoint(x: CGFloat(nx), y: CGFloat(ny)), auto: auto)

        case opFocusDist:
            guard packet.count >= 12 else { return }
            let mode = readUInt32LE(packet, at: 4)
            let dist = readFloatLE(packet, at: 8)
            if mode == 1 {
                camera?.setManualLensPosition(distance: dist)
            } else {
                camera?.setFocusLock(locked: false)
            }

        case opButtonEvent:
            guard packet.count >= 12 else { return }
            let action = readUInt32LE(packet, at: 4)
            let valInt = readInt32LE(packet, at: 8)
            let valFloat = readFloatLE(packet, at: 8)

            switch action {
            case 2: // ACTION_FLASH_TORCH
                camera?.setTorch(enabled: !(camera?.isTorchOn ?? false))
            case 3: // ACTION_FLIP_CAMERA
                camera?.flipCamera()
            case 4: // ACTION_ZOOM
                camera?.setZoom(factor: CGFloat(max(1, valInt)))
            case 5: // ACTION_FOCUS_LOCK
                camera?.setFocusLock(locked: valInt != 0)
            case 6: // ACTION_ISO
                camera?.setISO(value: Float(valInt))
            case 7: // ACTION_EXPOSURE_TIME
                camera?.setExposure(shutterSeconds: valFloat)
            case 8: // ACTION_EXPOSURE_BIAS
                camera?.setExposureBias(valFloat)
            case 9: // ACTION_WHITE_BALANCE
                camera?.setWhiteBalance(kelvin: Float(valInt), tint: camera?.wbTint ?? 0.0)
            case 14: // ACTION_CAMERA_LENS
                camera?.switchLens(lensIndex: Int(valInt), front: false)
            default:
                break
            }

        case opClientInfo, opActiveCfg:
            break

        default:
            break
        }
    }

    public func stop() {
        connection?.cancel()
        listener?.cancel()
        audio?.stop()
    }
}
