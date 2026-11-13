import Foundation
import Network

public final class UsbProtocolServer: ObservableObject {
    @Published public var isClientConnected: Bool = false
    private var listener: NWListener?
    private var connection: NWConnection?
    private let queue = DispatchQueue(label: "com.studio.usb.server", qos: .userInteractive)

    private var encoder: VideoEncoder?
    private var audio: AudioEngine?
    private weak var camera: CameraEngine?

    public init() {}

    public func start(camera: CameraEngine, port: UInt16 = 4699) {
        self.camera = camera
        self.encoder = VideoEncoder(width: 3840, height: 2160, fps: 30)
        self.audio = AudioEngine()

        camera.onVideoFrame = { [weak self] buffer in
            self?.encoder?.encode(sampleBuffer: buffer)
        }

        encoder?.onEncodedPacket = { [weak self] packet, isKey in
            self?.sendVideoPacket(packet, isKeyframe: isKey)
        }

        audio?.onAudioChunk = { [weak self] chunk in
            self?.sendAudioPacket(chunk)
        }

        do {
            let params = NWParameters.tcp
            params.allowLocalEndpointReuse = true
            listener = try NWListener(using: params, on: NWEndpoint.Port(rawValue: port)!)
            listener?.stateUpdateHandler = { state in
                switch state {
                case .ready:
                    print("[USB Server] Escuchando en puerto \(port)")
                default:
                    break
                }
            }
            listener?.newConnectionHandler = { [weak self] conn in
                self?.handleNewConnection(conn)
            }
            listener?.start(queue: queue)
            audio?.start()
        } catch {
            print("[USB Server] Fallo al iniciar listener: \(error)")
        }
    }

    private func handleNewConnection(_ conn: NWConnection) {
        self.connection?.cancel()
        self.connection = conn

        conn.stateUpdateHandler = { [weak self] state in
            switch state {
            case .ready:
                DispatchQueue.main.async { self?.isClientConnected = true }
                self?.sendHandshake()
                self?.receiveNextPacket()
            case .cancelled, .failed:
                DispatchQueue.main.async { self?.isClientConnected = false }
            default:
                break
            }
        }
        conn.start(queue: queue)
    }

    private func sendHandshake() {
        // Opcode 0x0A: Header announcing resolutions [(640, 480), (1280, 720), (1920, 1080), (2560, 1440), (3840, 2160)]
        var packet = Data()
        var opcode: UInt32 = 0x0000000A
        var modeCount: UInt32 = 5
        packet.append(Data(bytes: &opcode, count: 4))
        packet.append(Data(bytes: &modeCount, count: 4))

        let modes: [(UInt32, UInt32, Float)] = [
            (640, 480, 30.0),
            (1280, 720, 60.0),
            (1920, 1080, 60.0),
            (2560, 1440, 30.0),
            (3840, 2160, 30.0)
        ]

        for m in modes {
            var w = m.0
            var h = m.1
            var fps = m.2
            packet.append(Data(bytes: &w, count: 4))
            packet.append(Data(bytes: &h, count: 4))
            packet.append(Data(bytes: &fps, count: 4))
        }

        var totalSize: UInt32 = UInt32(packet.count + 4)
        var fullData = Data(bytes: &totalSize, count: 4)
        fullData.append(packet)

        connection?.send(content: fullData, completion: .idempotent)
    }

    private func sendVideoPacket(_ data: Data, isKeyframe: Bool) {
        guard isClientConnected else { return }
        var packet = Data()
        var opcode: UInt32 = isKeyframe ? 0x00000001 : 0x00000002
        var payloadLen: UInt32 = UInt32(data.count)

        var totalLen: UInt32 = payloadLen + 8
        packet.append(Data(bytes: &totalLen, count: 4))
        packet.append(Data(bytes: &opcode, count: 4))
        packet.append(data)

        connection?.send(content: packet, completion: .idempotent)
    }

    private func sendAudioPacket(_ data: Data) {
        guard isClientConnected else { return }
        var packet = Data()
        var opcode: UInt32 = 0x00000003
        var totalLen: UInt32 = UInt32(data.count + 8)

        packet.append(Data(bytes: &totalLen, count: 4))
        packet.append(Data(bytes: &opcode, count: 4))
        packet.append(data)

        connection?.send(content: packet, completion: .idempotent)
    }

    private func receiveNextPacket() {
        connection?.receive(minimumIncompleteLength: 4, maximumLength: 1024) { [weak self] content, _, isComplete, _ in
            guard let self = self, let data = content, data.count >= 4 else { return }
            self.parseRemoteCommand(data)
            if !isComplete {
                self.receiveNextPacket()
            }
        }
    }

    private func parseRemoteCommand(_ data: Data) {
        guard data.count >= 8 else { return }
        let total = data.prefix(4).withUnsafeBytes { $0.load(as: UInt32.self) }
        let opcode = data.subdata(in: 4..<8).withUnsafeBytes { $0.load(as: UInt32.self) }

        if opcode == 0x00000010 && data.count >= 16 { // Hardware Action
            let action = data.subdata(in: 8..<12).withUnsafeBytes { $0.load(as: UInt32.self) }
            let val = data.subdata(in: 12..<16).withUnsafeBytes { $0.load(as: Int32.self) }

            DispatchQueue.main.async {
                switch action {
                case 2: // Torch
                    self.camera?.setTorch(enabled: val > 0)
                case 4: // Zoom
                    self.camera?.setZoom(factor: CGFloat(val) / 100.0)
                case 6: // ISO
                    self.camera?.setISO(value: Float(val))
                case 9: // Kelvin WB
                    self.camera?.setWhiteBalance(kelvin: Float(val))
                default:
                    break
                }
            }
        }
    }

    public func stop() {
        connection?.cancel()
        listener?.cancel()
        audio?.stop()
    }
}
