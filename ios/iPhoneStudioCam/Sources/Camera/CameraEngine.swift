import Foundation
import Combine
import AVFoundation
import CoreMedia
import Photos
import UIKit

public enum CinemaPreset: String, CaseIterable, Identifiable {
    case uhd60 = "4K 60"
    case uhd30 = "4K 30"
    case uhd24 = "4K 24"
    case fhd60 = "1080p 60"
    case fhd120 = "1080p 120"

    public var id: String { rawValue }
    public var width: Int32 {
        switch self {
        case .uhd60, .uhd30, .uhd24: return 3840
        case .fhd60, .fhd120: return 1920
        }
    }
    public var height: Int32 {
        switch self {
        case .uhd60, .uhd30, .uhd24: return 2160
        case .fhd60, .fhd120: return 1080
        }
    }
    public var fps: Int32 {
        switch self {
        case .uhd60, .fhd60: return 60
        case .uhd30: return 30
        case .uhd24: return 24
        case .fhd120: return 120
        }
    }
    public var recordBitrateMbps: Int {
        switch self {
        case .uhd60: return 85
        case .uhd30: return 70
        case .uhd24: return 60
        case .fhd120: return 65
        case .fhd60: return 50
        }
    }
}

public final class CameraEngine: NSObject, ObservableObject,
    AVCaptureVideoDataOutputSampleBufferDelegate,
    AVCaptureAudioDataOutputSampleBufferDelegate,
    AVCapturePhotoCaptureDelegate {

    @Published public var isRunning: Bool = false
    @Published public var selectedPreset: CinemaPreset = .uhd60
    @Published public var currentWidth: Int32 = 3840
    @Published public var currentHeight: Int32 = 2160
    @Published public var currentFPS: Double = 60.0
    @Published public var isFrontCamera: Bool = false
    @Published public var isTorchOn: Bool = false
    @Published public var isAFlocked: Bool = false
    @Published public var shutter180Locked: Bool = false
    @Published public var isoValue: Float = -1.0
    @Published public var shutterSeconds: Float = -1.0
    @Published public var evBias: Float = 0.0
    @Published public var wbKelvin: Float = -1.0
    @Published public var wbTint: Float = 0.0
    @Published public var focusPosition: Float = 0.5
    @Published public var zoomFactor: CGFloat = 1.0
    @Published public var activeLensIndex: Int = 0
    @Published public var stabilizationEnabled: Bool = true
    @Published public var supports10Bit: Bool = false
    @Published public var supportsDisplayP3: Bool = false
    @Published public var supportsRawDNG: Bool = false
    @Published public var thermalLabel: String = "Nominal"
    @Published public var blackoutEnabled: Bool = false
    @Published public var photoStatusMessage: String = ""

    public let session = AVCaptureSession()
    public let recorder = CinemaRecorder()

    private var videoDevice: AVCaptureDevice?
    private var videoInput: AVCaptureDeviceInput?
    private var audioInput: AVCaptureDeviceInput?
    private let videoOutput = AVCaptureVideoDataOutput()
    private let audioOutput = AVCaptureAudioDataOutput()
    private let photoOutput = AVCapturePhotoOutput()
    private let sessionQueue = DispatchQueue(label: "com.studio.camera.session", qos: .userInitiated)
    private let videoFrameQueue = DispatchQueue(label: "com.studio.camera.frames", qos: .userInteractive)
    private let audioFrameQueue = DispatchQueue(label: "com.studio.camera.audio", qos: .userInteractive)
    private var pendingRawData: Data?
    private var pendingHeifData: Data?

    public var onVideoFrame: ((CMSampleBuffer) -> Void)?
    public var onAudioPCM: ((Data) -> Void)?

    public override init() {
        super.init()
        updateThermalLabel()
        NotificationCenter.default.addObserver(
            self,
            selector: #selector(handleThermalChange),
            name: ProcessInfo.thermalStateDidChangeNotification,
            object: nil
        )
        setupSession()
    }

    deinit {
        NotificationCenter.default.removeObserver(self)
    }

    @objc private func handleThermalChange() {
        updateThermalLabel()
    }

    private func updateThermalLabel() {
        let label: String
        switch ProcessInfo.processInfo.thermalState {
        case .nominal: label = "Nominal"
        case .fair: label = "Tibio"
        case .serious: label = "Alto"
        case .critical: label = "Critico"
        @unknown default: label = "Desconocido"
        }
        DispatchQueue.main.async {
            self.thermalLabel = label
        }
    }

    private func setupSession() {
        sessionQueue.async { [weak self] in
            guard let self = self else { return }
            self.session.beginConfiguration()
            self.session.automaticallyConfiguresCaptureDeviceForWideColor = true
            self.session.sessionPreset = .inputPriority

            let device = self.discoverDevice(lensIndex: 0, front: false)
            self.videoDevice = device

            if let device = device, let input = try? AVCaptureDeviceInput(device: device) {
                if self.session.canAddInput(input) {
                    self.session.addInput(input)
                    self.videoInput = input
                }
            }

            if let mic = AVCaptureDevice.default(for: .audio),
               let aIn = try? AVCaptureDeviceInput(device: mic),
               self.session.canAddInput(aIn) {
                self.session.addInput(aIn)
                self.audioInput = aIn
            }

            self.videoOutput.alwaysDiscardsLateVideoFrames = true
            self.videoOutput.setSampleBufferDelegate(self, queue: self.videoFrameQueue)
            if self.session.canAddOutput(self.videoOutput) {
                self.session.addOutput(self.videoOutput)
            }

            self.audioOutput.setSampleBufferDelegate(self, queue: self.audioFrameQueue)
            if self.session.canAddOutput(self.audioOutput) {
                self.session.addOutput(self.audioOutput)
            }

            if self.session.canAddOutput(self.photoOutput) {
                self.session.addOutput(self.photoOutput)
                self.photoOutput.isHighResolutionCaptureEnabled = true
            }

            if let device = device {
                self.configureBestFormat(device: device, width: self.selectedPreset.width, height: self.selectedPreset.height, fps: self.selectedPreset.fps)
            }

            let rawSupported = !self.photoOutput.availableRawPhotoPixelFormatTypes.isEmpty
            DispatchQueue.main.async {
                self.supportsRawDNG = rawSupported
            }
            self.session.commitConfiguration()
        }
    }

    private func discoverDevice(lensIndex: Int, front: Bool) -> AVCaptureDevice? {
        if front {
            return AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .front)
        }
        switch lensIndex {
        case 1:
            return AVCaptureDevice.default(.builtInTelephotoCamera, for: .video, position: .back)
                ?? AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .back)
        case 2:
            if #available(iOS 13.0, *) {
                return AVCaptureDevice.default(.builtInUltraWideCamera, for: .video, position: .back)
                    ?? AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .back)
            }
            return AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .back)
        default:
            return AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .back)
        }
    }

    private func configureBestFormat(device: AVCaptureDevice, width: Int32, height: Int32, fps: Int32) {
        let targetFPS = Double(fps)
        var bestFormat: AVCaptureDevice.Format?
        var bestScore = -1
        var bestIs10Bit = false
        var bestP3 = false

        let k10BitBiPlanar: FourCharCode = kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange
        let k8BitFull: FourCharCode = kCVPixelFormatType_420YpCbCr8BiPlanarFullRange
        let k8BitVideo: FourCharCode = kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange

        for fmt in device.formats {
            let dims = CMVideoFormatDescriptionGetDimensions(fmt.formatDescription)
            if dims.width != width || dims.height != height {
                continue
            }
            let supportsFPS = fmt.videoSupportedFrameRateRanges.contains {
                $0.minFrameRate <= targetFPS && targetFPS <= $0.maxFrameRate
            }
            if !supportsFPS { continue }

            let subType = CMFormatDescriptionGetMediaSubType(fmt.formatDescription)
            let is10Bit = (subType == k10BitBiPlanar)
            let hasP3 = fmt.supportedColorSpaces.contains(.P3_D65)
            let score = (is10Bit ? 100 : 0) + (hasP3 ? 25 : 0) + (subType == k8BitFull ? 5 : 0)
            if score > bestScore {
                bestScore = score
                bestFormat = fmt
                bestIs10Bit = is10Bit
                bestP3 = hasP3
            }
        }

        // Fallback: closest match by max resolution & FPS if exact requested mode unsupported
        if bestFormat == nil {
            for fmt in device.formats {
                let dims = CMVideoFormatDescriptionGetDimensions(fmt.formatDescription)
                let supportsFPS = fmt.videoSupportedFrameRateRanges.contains {
                    $0.minFrameRate <= targetFPS && targetFPS <= $0.maxFrameRate
                }
                if !supportsFPS { continue }
                let diff = abs(Int(dims.width) - Int(width)) + abs(Int(dims.height) - Int(height))
                let score = 10000 - diff + (fmt.supportedColorSpaces.contains(.P3_D65) ? 25 : 0)
                if score > bestScore {
                    bestScore = score
                    bestFormat = fmt
                    let subType = CMFormatDescriptionGetMediaSubType(fmt.formatDescription)
                    bestIs10Bit = (subType == k10BitBiPlanar)
                    bestP3 = fmt.supportedColorSpaces.contains(.P3_D65)
                }
            }
        }

        guard let chosen = bestFormat else { return }
        let chosenDims = CMVideoFormatDescriptionGetDimensions(chosen.formatDescription)

        do {
            try device.lockForConfiguration()
            device.activeFormat = chosen
            let frameDuration = CMTime(value: 1, timescale: fps)
            device.activeVideoMinFrameDuration = frameDuration
            device.activeVideoMaxFrameDuration = frameDuration

            if bestP3 && chosen.supportedColorSpaces.contains(.P3_D65) {
                device.activeColorSpace = .P3_D65
            } else if chosen.supportedColorSpaces.contains(.sRGB) {
                device.activeColorSpace = .sRGB
            }
            if device.isLowLightBoostSupported {
                device.automaticallyEnablesLowLightBoostWhenAvailable = true
            }
            device.unlockForConfiguration()

            let targetPixelFmt: OSType = bestIs10Bit ? k10BitBiPlanar : k8BitVideo
            self.videoOutput.videoSettings = [
                kCVPixelBufferPixelFormatTypeKey as String: Int(targetPixelFmt)
            ]

            if let conn = self.videoOutput.connection(with: .video) {
                if conn.isVideoStabilizationSupported {
                    conn.preferredVideoStabilizationMode = self.stabilizationEnabled ? bestStabilizationMode(for: chosen) : .off
                }
                if conn.isVideoOrientationSupported {
                    conn.videoOrientation = .landscapeRight
                }
            }

            DispatchQueue.main.async {
                self.currentWidth = chosenDims.width
                self.currentHeight = chosenDims.height
                self.currentFPS = Double(fps)
                self.supports10Bit = bestIs10Bit
                self.supportsDisplayP3 = bestP3
            }

            if self.shutter180Locked {
                self.applyShutter180Internal(enabled: true, fps: fps)
            }
        } catch {
            print("[CameraEngine] Format config error: \(error)")
        }
    }

    private func bestStabilizationMode(for format: AVCaptureDevice.Format) -> AVCaptureVideoStabilizationMode {
        if #available(iOS 13.0, *), format.isVideoStabilizationModeSupported(.cinematicExtended) {
            return .cinematicExtended
        }
        if format.isVideoStabilizationModeSupported(.cinematic) {
            return .cinematic
        }
        if format.isVideoStabilizationModeSupported(.standard) {
            return .standard
        }
        return .off
    }

    public func startSession() {
        DispatchQueue.main.async {
            UIApplication.shared.isIdleTimerDisabled = true
        }
        sessionQueue.async { [weak self] in
            guard let self = self, !self.session.isRunning else { return }
            self.session.startRunning()
            DispatchQueue.main.async { self.isRunning = true }
        }
    }

    public func stopSession() {
        if recorder.isRecording {
            recorder.stop()
        }
        sessionQueue.async { [weak self] in
            guard let self = self, self.session.isRunning else { return }
            self.session.stopRunning()
            DispatchQueue.main.async {
                self.isRunning = false
                UIApplication.shared.isIdleTimerDisabled = false
            }
        }
    }

    public func selectPreset(_ preset: CinemaPreset) {
        DispatchQueue.main.async { self.selectedPreset = preset }
        applyFormat(width: preset.width, height: preset.height, fps: preset.fps)
    }

    public func applyFormat(width: Int32, height: Int32, fps: Int32) {
        sessionQueue.async { [weak self] in
            guard let self = self, let device = self.videoDevice else { return }
            self.session.beginConfiguration()
            self.configureBestFormat(device: device, width: width, height: height, fps: fps)
            self.session.commitConfiguration()
        }
    }

    public func toggleRecording() {
        if recorder.isRecording {
            recorder.stop()
        } else {
            let br = selectedPreset.recordBitrateMbps
            recorder.start(
                width: Int(currentWidth),
                height: Int(currentHeight),
                fps: Int(currentFPS),
                bitrateMbps: br,
                use10Bit: supports10Bit,
                useDisplayP3: supportsDisplayP3
            )
        }
    }

    public func captureRawPhoto() {
        sessionQueue.async { [weak self] in
            guard let self = self else { return }
            self.pendingRawData = nil
            self.pendingHeifData = nil

            let settings: AVCapturePhotoSettings
            if let rawType = self.photoOutput.availableRawPhotoPixelFormatTypes.first {
                if self.photoOutput.availablePhotoCodecTypes.contains(.hevc) {
                    settings = AVCapturePhotoSettings(
                        rawPixelFormatType: rawType,
                        processedFormat: [AVVideoCodecKey: AVVideoCodecType.hevc]
                    )
                } else {
                    settings = AVCapturePhotoSettings(rawPixelFormatType: rawType)
                }
            } else if self.photoOutput.availablePhotoCodecTypes.contains(.hevc) {
                settings = AVCapturePhotoSettings(format: [AVVideoCodecKey: AVVideoCodecType.hevc])
            } else {
                settings = AVCapturePhotoSettings()
            }
            settings.isHighResolutionPhotoEnabled = true
            self.photoOutput.capturePhoto(with: settings, delegate: self)
            DispatchQueue.main.async {
                self.photoStatusMessage = "Capturando RAW DNG..."
            }
        }
    }

    public func photoOutput(_ output: AVCapturePhotoOutput, didFinishProcessingPhoto photo: AVCapturePhoto, error: Error?) {
        if let error = error {
            DispatchQueue.main.async {
                self.photoStatusMessage = "Error foto: \(error.localizedDescription)"
            }
            return
        }
        guard let data = photo.fileDataRepresentation() else { return }
        if photo.isRawPhoto {
            pendingRawData = data
        } else {
            pendingHeifData = data
        }
    }

    public func photoOutput(_ output: AVCapturePhotoOutput, didFinishCaptureFor resolvedSettings: AVCaptureResolvedPhotoSettings, error: Error?) {
        if let error = error {
            DispatchQueue.main.async {
                self.photoStatusMessage = "Error captura: \(error.localizedDescription)"
            }
            return
        }
        let rawData = pendingRawData
        let heifData = pendingHeifData
        pendingRawData = nil
        pendingHeifData = nil
        guard rawData != nil || heifData != nil else { return }

        PHPhotoLibrary.requestAuthorization(for: .addOnly) { [weak self] status in
            guard status == .authorized || status == .limited else {
                DispatchQueue.main.async {
                    self?.photoStatusMessage = "Permiso de Fotos requerido"
                }
                return
            }
            PHPhotoLibrary.shared().performChanges({
                let request = PHAssetCreationRequest.forAsset()
                if let heif = heifData {
                    let opts = PHAssetResourceCreationOptions()
                    opts.uniformTypeIdentifier = "public.heic"
                    request.addResource(with: .photo, data: heif, options: opts)
                }
                if let raw = rawData {
                    let opts = PHAssetResourceCreationOptions()
                    opts.uniformTypeIdentifier = "com.adobe.raw-image"
                    request.addResource(with: heifData == nil ? .photo : .alternatePhoto, data: raw, options: opts)
                }
            }) { ok, err in
                DispatchQueue.main.async {
                    if ok {
                        self?.photoStatusMessage = rawData != nil ? "RAW DNG guardado en Fotos" : "Foto HEIF guardada"
                    } else {
                        self?.photoStatusMessage = "Error guardando: \(err?.localizedDescription ?? "desconocido")"
                    }
                }
            }
        }
    }

    public func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer, from connection: AVCaptureConnection) {
        if output === videoOutput {
            recorder.appendVideoSampleBuffer(sampleBuffer)
            onVideoFrame?(sampleBuffer)
        } else if output === audioOutput {
            recorder.appendAudioSampleBuffer(sampleBuffer)
            if let pcm = extractPCM16(from: sampleBuffer) {
                onAudioPCM?(pcm)
            }
        }
    }

    private func extractPCM16(from sampleBuffer: CMSampleBuffer) -> Data? {
        guard let blockBuffer = CMSampleBufferGetDataBuffer(sampleBuffer) else { return nil }
        var length = 0
        var pointer: UnsafeMutablePointer<Int8>?
        guard CMBlockBufferGetDataPointer(blockBuffer, atOffset: 0, lengthAtOffsetOut: nil, totalLengthOut: &length, dataPointerOut: &pointer) == kCMBlockBufferNoErr,
              let ptr = pointer, length > 0 else { return nil }
        return Data(bytes: ptr, count: length)
    }

    public func setTorch(enabled: Bool) {
        sessionQueue.async { [weak self] in
            guard let device = self?.videoDevice, device.hasTorch else { return }
            try? device.lockForConfiguration()
            device.torchMode = enabled ? .on : .off
            device.unlockForConfiguration()
            DispatchQueue.main.async { self?.isTorchOn = enabled }
        }
    }

    public func flipCamera() {
        switchLens(lensIndex: activeLensIndex, front: !isFrontCamera)
    }

    public func switchLens(lensIndex: Int, front: Bool = false) {
        sessionQueue.async { [weak self] in
            guard let self = self,
                  let nextDevice = self.discoverDevice(lensIndex: lensIndex, front: front),
                  let nextInput = try? AVCaptureDeviceInput(device: nextDevice) else { return }

            self.session.beginConfiguration()
            if let prev = self.videoInput {
                self.session.removeInput(prev)
            }
            if self.session.canAddInput(nextInput) {
                self.session.addInput(nextInput)
                self.videoInput = nextInput
                self.videoDevice = nextDevice
                self.configureBestFormat(device: nextDevice, width: self.selectedPreset.width, height: self.selectedPreset.height, fps: self.selectedPreset.fps)
                DispatchQueue.main.async {
                    self.activeLensIndex = lensIndex
                    self.isFrontCamera = front
                }
            } else if let prev = self.videoInput {
                self.session.addInput(prev)
            }
            self.session.commitConfiguration()
        }
    }

    public func setStabilization(enabled: Bool) {
        sessionQueue.async { [weak self] in
            guard let self = self,
                  let device = self.videoDevice,
                  let conn = self.videoOutput.connection(with: .video),
                  conn.isVideoStabilizationSupported else { return }
            conn.preferredVideoStabilizationMode = enabled ? self.bestStabilizationMode(for: device.activeFormat) : .off
            DispatchQueue.main.async { self.stabilizationEnabled = enabled }
        }
    }

    public func setZoom(factor: CGFloat) {
        sessionQueue.async { [weak self] in
            guard let device = self?.videoDevice else { return }
            let clamped = max(1.0, min(factor, min(8.0, device.activeFormat.videoMaxZoomFactor)))
            try? device.lockForConfiguration()
            device.ramp(toVideoZoomFactor: clamped, withRate: 8.0)
            device.unlockForConfiguration()
            DispatchQueue.main.async { self?.zoomFactor = clamped }
        }
    }

    public func setFocus(point: CGPoint, auto: Bool = true) {
        sessionQueue.async { [weak self] in
            guard let device = self?.videoDevice else { return }
            try? device.lockForConfiguration()
            if device.isFocusPointOfInterestSupported {
                device.focusPointOfInterest = CGPoint(x: max(0, min(1, point.x)), y: max(0, min(1, point.y)))
                device.focusMode = auto ? .autoFocus : .locked
            }
            if device.isExposurePointOfInterestSupported && auto {
                device.exposurePointOfInterest = CGPoint(x: max(0, min(1, point.x)), y: max(0, min(1, point.y)))
                device.exposureMode = .continuousAutoExposure
            }
            device.unlockForConfiguration()
            DispatchQueue.main.async { self?.isAFlocked = !auto }
        }
    }

    public func setFocusLock(locked: Bool) {
        sessionQueue.async { [weak self] in
            guard let device = self?.videoDevice else { return }
            try? device.lockForConfiguration()
            if locked {
                device.focusMode = .locked
            } else if device.isFocusModeSupported(.continuousAutoFocus) {
                device.focusMode = .continuousAutoFocus
            }
            device.unlockForConfiguration()
            DispatchQueue.main.async { self?.isAFlocked = locked }
        }
    }

    public func setManualLensPosition(distance: Float) {
        sessionQueue.async { [weak self] in
            guard let device = self?.videoDevice, device.isLockingFocusWithCustomLensPositionSupported else { return }
            let clamped = max(0.0, min(1.0, distance))
            try? device.lockForConfiguration()
            device.setFocusModeLocked(lensPosition: clamped) { _ in }
            device.unlockForConfiguration()
            DispatchQueue.main.async {
                self?.focusPosition = clamped
                self?.isAFlocked = true
            }
        }
    }

    public func setExposureBias(_ ev: Float) {
        sessionQueue.async { [weak self] in
            guard let device = self?.videoDevice else { return }
            let clamped = max(device.minExposureTargetBias, min(ev, device.maxExposureTargetBias))
            try? device.lockForConfiguration()
            device.setExposureTargetBias(clamped) { _ in }
            device.unlockForConfiguration()
            DispatchQueue.main.async { self?.evBias = clamped }
        }
    }

    public func setShutter180(enabled: Bool) {
        DispatchQueue.main.async { self.shutter180Locked = enabled }
        sessionQueue.async { [weak self] in
            guard let self = self else { return }
            self.applyShutter180Internal(enabled: enabled, fps: Int32(max(24, Int(self.currentFPS))))
        }
    }

    private func applyShutter180Internal(enabled: Bool, fps: Int32) {
        if !enabled {
            setExposure(shutterSeconds: -1.0)
            return
        }
        let targetSec = 1.0 / (2.0 * Float(max(24, fps)))
        setExposure(shutterSeconds: targetSec)
    }

    public func setExposure(shutterSeconds: Float) {
        sessionQueue.async { [weak self] in
            guard let self = self, let device = self.videoDevice else { return }
            try? device.lockForConfiguration()
            if shutterSeconds <= 0 {
                device.exposureMode = .continuousAutoExposure
                DispatchQueue.main.async { self.shutterSeconds = -1.0 }
            } else {
                let rawDuration = CMTimeMakeWithSeconds(Double(shutterSeconds), preferredTimescale: 1_000_000)
                let minD = device.activeFormat.minExposureDuration
                let maxD = device.activeFormat.maxExposureDuration
                let clampedD = max(minD, min(maxD, rawDuration))
                let iso = self.isoValue > 0
                    ? max(device.activeFormat.minISO, min(self.isoValue, device.activeFormat.maxISO))
                    : max(device.activeFormat.minISO, min(device.iso, device.activeFormat.maxISO))
                device.setExposureModeCustom(duration: clampedD, iso: iso) { _ in }
                DispatchQueue.main.async { self.shutterSeconds = Float(CMTimeGetSeconds(clampedD)) }
            }
            device.unlockForConfiguration()
        }
    }

    public func setWhiteBalance(kelvin: Float, tint: Float = 0.0) {
        sessionQueue.async { [weak self] in
            guard let device = self?.videoDevice else { return }
            try? device.lockForConfiguration()
            if kelvin <= 0 {
                device.whiteBalanceMode = .continuousAutoWhiteBalance
                DispatchQueue.main.async {
                    self?.wbKelvin = -1.0
                    self?.wbTint = 0.0
                }
            } else {
                let clampedK = max(2500.0, min(9000.0, kelvin))
                let clampedT = max(-150.0, min(150.0, tint))
                let tempTint = AVCaptureDevice.WhiteBalanceTemperatureAndTintValues(temperature: clampedK, tint: clampedT)
                var gains = device.deviceWhiteBalanceGains(for: tempTint)
                gains.redGain = max(1.0, min(gains.redGain, device.maxWhiteBalanceGain))
                gains.greenGain = max(1.0, min(gains.greenGain, device.maxWhiteBalanceGain))
                gains.blueGain = max(1.0, min(gains.blueGain, device.maxWhiteBalanceGain))
                device.setWhiteBalanceModeLocked(with: gains) { _ in }
                DispatchQueue.main.async {
                    self?.wbKelvin = clampedK
                    self?.wbTint = clampedT
                }
            }
            device.unlockForConfiguration()
        }
    }

    public func setISO(value: Float) {
        sessionQueue.async { [weak self] in
            guard let device = self?.videoDevice else { return }
            try? device.lockForConfiguration()
            if value <= 0 {
                device.exposureMode = .continuousAutoExposure
                DispatchQueue.main.async { self?.isoValue = -1.0 }
            } else {
                let clamped = max(device.activeFormat.minISO, min(value, device.activeFormat.maxISO))
                let duration = (self?.shutterSeconds ?? -1.0) > 0
                    ? CMTimeMakeWithSeconds(Double(self?.shutterSeconds ?? 0.016), preferredTimescale: 1_000_000)
                    : AVCaptureDevice.currentExposureDuration
                let safeDuration = max(device.activeFormat.minExposureDuration, min(device.activeFormat.maxExposureDuration, duration))
                device.setExposureModeCustom(duration: safeDuration, iso: clamped) { _ in }
                DispatchQueue.main.async { self?.isoValue = clamped }
            }
            device.unlockForConfiguration()
        }
    }
}
