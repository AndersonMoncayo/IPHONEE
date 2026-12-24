import Foundation
import Combine
import AVFoundation
import CoreMedia
import Photos

public final class CinemaRecorder: ObservableObject {
    @Published public var isRecording: Bool = false
    @Published public var recordingDuration: TimeInterval = 0
    @Published public var lastStatusMessage: String = ""

    private let writeQueue = DispatchQueue(label: "com.studio.cinema.recorder", qos: .userInitiated)
    private var assetWriter: AVAssetWriter?
    private var videoInput: AVAssetWriterInput?
    private var audioInput: AVAssetWriterInput?
    private var outputURL: URL?
    private var sessionStarted: Bool = false
    private var startHostTime: CMTime = .invalid
    private var durationTimer: Timer?
    private var recordingStartDate: Date?

    public init() {}

    public func start(
        width: Int,
        height: Int,
        fps: Int,
        bitrateMbps: Int,
        use10Bit: Bool,
        useDisplayP3: Bool
    ) {
        writeQueue.async { [weak self] in
            guard let self = self, self.assetWriter == nil else { return }

            let stamp = Int(Date().timeIntervalSince1970)
            let url = FileManager.default.temporaryDirectory
                .appendingPathComponent("iPhoneCinema_\(width)x\(height)_\(fps)fps_\(stamp).mov")
            try? FileManager.default.removeItem(at: url)

            do {
                let writer = try AVAssetWriter(outputURL: url, fileType: .mov)
                let colorProps: [String: Any]
                if useDisplayP3 {
                    colorProps = [
                        AVVideoColorPrimariesKey: AVVideoColorPrimaries_P3_D65,
                        AVVideoTransferFunctionKey: AVVideoTransferFunction_ITU_R_709_2,
                        AVVideoYCbCrMatrixKey: AVVideoYCbCrMatrix_ITU_R_709_2
                    ]
                } else {
                    colorProps = [
                        AVVideoColorPrimariesKey: AVVideoColorPrimaries_ITU_R_709_2,
                        AVVideoTransferFunctionKey: AVVideoTransferFunction_ITU_R_709_2,
                        AVVideoYCbCrMatrixKey: AVVideoYCbCrMatrix_ITU_R_709_2
                    ]
                }

                let profileKey: String = use10Bit ? "HEVC_Main10_AutoLevel" : "HEVC_Main_AutoLevel"
                let compressionProps: [String: Any] = [
                    AVVideoAverageBitRateKey: bitrateMbps * 1_000_000,
                    AVVideoExpectedSourceFrameRateKey: fps,
                    AVVideoMaxKeyFrameIntervalKey: fps,
                    AVVideoAllowFrameReorderingKey: false,
                    AVVideoProfileLevelKey: profileKey
                ]

                let videoSettings: [String: Any] = [
                    AVVideoCodecKey: AVVideoCodecType.hevc,
                    AVVideoWidthKey: width,
                    AVVideoHeightKey: height,
                    AVVideoCompressionPropertiesKey: compressionProps,
                    AVVideoColorPropertiesKey: colorProps
                ]

                let vInput = AVAssetWriterInput(mediaType: .video, outputSettings: videoSettings)
                vInput.expectsMediaDataInRealTime = true

                if writer.canAdd(vInput) {
                    writer.add(vInput)
                    self.videoInput = vInput
                } else {
                    throw NSError(domain: "CinemaRecorder", code: -1, userInfo: [
                        NSLocalizedDescriptionKey: "No se pudo configurar la entrada HEVC \(width)x\(height)."
                    ])
                }

                let audioSettings: [String: Any] = [
                    AVFormatIDKey: kAudioFormatLinearPCM,
                    AVSampleRateKey: 48000,
                    AVNumberOfChannelsKey: 2,
                    AVLinearPCMBitDepthKey: 16,
                    AVLinearPCMIsBigEndianKey: false,
                    AVLinearPCMIsFloatKey: false,
                    AVLinearPCMIsNonInterleaved: false
                ]
                let aInput = AVAssetWriterInput(mediaType: .audio, outputSettings: audioSettings)
                aInput.expectsMediaDataInRealTime = true
                if writer.canAdd(aInput) {
                    writer.add(aInput)
                    self.audioInput = aInput
                }

                writer.startWriting()
                self.assetWriter = writer
                self.outputURL = url
                self.sessionStarted = false
                self.startHostTime = .invalid

                DispatchQueue.main.async {
                    self.isRecording = true
                    self.recordingDuration = 0
                    self.recordingStartDate = Date()
                    self.lastStatusMessage = "Grabando \(width)x\(height) \(fps)fps \(bitrateMbps) Mbps"
                    self.startDurationTimer()
                }
            } catch {
                DispatchQueue.main.async {
                    self.isRecording = false
                    self.lastStatusMessage = "Error REC: \(error.localizedDescription)"
                }
            }
        }
    }

    public func appendVideoSampleBuffer(_ sampleBuffer: CMSampleBuffer) {
        guard isRecording else { return }
        writeQueue.async { [weak self] in
            guard let self = self,
                  let writer = self.assetWriter,
                  let vInput = self.videoInput,
                  writer.status == .writing else { return }

            let pts = CMSampleBufferGetPresentationTimeStamp(sampleBuffer)
            if !self.sessionStarted {
                writer.startSession(atSourceTime: pts)
                self.startHostTime = pts
                self.sessionStarted = true
            }
            if vInput.isReadyForMoreMediaData {
                vInput.append(sampleBuffer)
            }
        }
    }

    public func appendAudioSampleBuffer(_ sampleBuffer: CMSampleBuffer) {
        guard isRecording else { return }
        writeQueue.async { [weak self] in
            guard let self = self,
                  self.sessionStarted,
                  let writer = self.assetWriter,
                  let aInput = self.audioInput,
                  writer.status == .writing else { return }

            if aInput.isReadyForMoreMediaData {
                aInput.append(sampleBuffer)
            }
        }
    }

    public func stop() {
        writeQueue.async { [weak self] in
            guard let self = self, let writer = self.assetWriter else { return }
            self.videoInput?.markAsFinished()
            self.audioInput?.markAsFinished()

            let savedURL = self.outputURL
            self.assetWriter = nil
            self.videoInput = nil
            self.audioInput = nil
            self.outputURL = nil
            self.sessionStarted = false

            DispatchQueue.main.async {
                self.stopDurationTimer()
                self.isRecording = false
                self.lastStatusMessage = "Guardando en Fotos..."
            }

            writer.finishWriting { [weak self] in
                guard let self = self else { return }
                if let err = writer.error {
                    DispatchQueue.main.async {
                        self.lastStatusMessage = "Error al cerrar: \(err.localizedDescription)"
                    }
                    return
                }
                guard let url = savedURL else { return }
                self.saveVideoToPhotos(url: url)
            }
        }
    }

    private func saveVideoToPhotos(url: URL) {
        PHPhotoLibrary.requestAuthorization(for: .addOnly) { [weak self] status in
            guard status == .authorized || status == .limited else {
                DispatchQueue.main.async {
                    self?.lastStatusMessage = "Permiso de Fotos denegado; clip en Temp"
                }
                return
            }
            PHPhotoLibrary.shared().performChanges({
                PHAssetChangeRequest.creationRequestForAssetFromVideo(atFileURL: url)
            }) { success, error in
                try? FileManager.default.removeItem(at: url)
                DispatchQueue.main.async {
                    if success {
                        self?.lastStatusMessage = "Guardado en Fotos (HEVC Pro)"
                    } else {
                        self?.lastStatusMessage = "Error Fotos: \(error?.localizedDescription ?? "desconocido")"
                    }
                }
            }
        }
    }

    private func startDurationTimer() {
        stopDurationTimer()
        durationTimer = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] _ in
            guard let self = self, let start = self.recordingStartDate else { return }
            self.recordingDuration = Date().timeIntervalSince(start)
        }
    }

    private func stopDurationTimer() {
        durationTimer?.invalidate()
        durationTimer = nil
    }
}
