import Foundation
import AVFoundation
import UIKit

public final class CameraEngine: NSObject, ObservableObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    @Published public var isRunning: Bool = false
    @Published public var currentFPS: Double = 30.0
    @Published public var isFrontCamera: Bool = false
    @Published public var isTorchOn: Bool = false

    public let session = AVCaptureSession()
    private var videoDevice: AVCaptureDevice?
    private var videoInput: AVCaptureDeviceInput?
    private let videoOutput = AVCaptureVideoDataOutput()
    private let sessionQueue = DispatchQueue(label: "com.studio.camera.session", qos: .userInitiated)

    public var onVideoFrame: ((CMSampleBuffer) -> Void)?

    public override init() {
        super.init()
        setupSession()
    }

    private func setupSession() {
        sessionQueue.async { [weak self] in
            guard let self = self else { return }
            self.session.beginConfiguration()
            self.session.sessionPreset = .hd3840x2160 // Default 4K Ultra HD

            let device = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .back)
            self.videoDevice = device

            if let device = device, let input = try? AVCaptureDeviceInput(device: device) {
                if self.session.canAddInput(input) {
                    self.session.addInput(input)
                    self.videoInput = input
                }
            }

            self.videoOutput.alwaysDiscardsLateVideoFrames = true
            self.videoOutput.videoSettings = [
                kCVPixelBufferPixelFormatTypeKey as String: Int(kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange)
            ]
            self.videoOutput.setSampleBufferDelegate(self, queue: DispatchQueue(label: "com.studio.camera.frames", qos: .userInteractive))

            if self.session.canAddOutput(self.videoOutput) {
                self.session.addOutput(self.videoOutput)
            }

            self.session.commitConfiguration()
        }
    }

    public func startSession() {
        sessionQueue.async { [weak self] in
            guard let self = self, !self.session.isRunning else { return }
            self.session.startRunning()
            DispatchQueue.main.async { self.isRunning = true }
        }
    }

    public func stopSession() {
        sessionQueue.async { [weak self] in
            guard let self = self, self.session.isRunning else { return }
            self.session.stopRunning()
            DispatchQueue.main.async { self.isRunning = false }
        }
    }

    public func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer, from connection: AVCaptureConnection) {
        onVideoFrame?(sampleBuffer)
    }

    // Hardware Remote Control Handlers
    public func setTorch(enabled: Bool) {
        guard let device = videoDevice, device.hasTorch else { return }
        try? device.lockForConfiguration()
        device.torchMode = enabled ? .on : .off
        device.unlockForConfiguration()
        DispatchQueue.main.async { self.isTorchOn = enabled }
    }

    public func setZoom(factor: CGFloat) {
        guard let device = videoDevice else { return }
        try? device.lockForConfiguration()
        device.videoZoomFactor = max(1.0, min(factor, device.activeFormat.videoMaxZoomFactor))
        device.unlockForConfiguration()
    }

    public func setFocus(point: CGPoint) {
        guard let device = videoDevice, device.isFocusPointOfInterestSupported else { return }
        try? device.lockForConfiguration()
        device.focusPointOfInterest = point
        device.focusMode = .autoFocus
        device.unlockForConfiguration()
    }

    public func setManualLensPosition(distance: Float) {
        guard let device = videoDevice, device.isLockingFocusWithCustomLensPositionSupported else { return }
        try? device.lockForConfiguration()
        device.setFocusModeLocked(lensPosition: max(0.0, min(1.0, distance))) { _ in }
        device.unlockForConfiguration()
    }

    public func setWhiteBalance(kelvin: Float) {
        guard let device = videoDevice else { return }
        try? device.lockForConfiguration()
        if kelvin < 0 {
            device.whiteBalanceMode = .continuousAutoWhiteBalance
        } else {
            let tempGains = AVCaptureDevice.WhiteBalanceTemperatureAndTintValues(temperature: kelvin, tint: 0)
            var gains = device.deviceWhiteBalanceGains(for: tempGains)
            gains.redGain = max(1.0, min(gains.redGain, device.maxWhiteBalanceGain))
            gains.greenGain = max(1.0, min(gains.greenGain, device.maxWhiteBalanceGain))
            gains.blueGain = max(1.0, min(gains.blueGain, device.maxWhiteBalanceGain))
            device.setWhiteBalanceModeLocked(with: gains) { _ in }
        }
        device.unlockForConfiguration()
    }

    public func setISO(value: Float) {
        guard let device = videoDevice else { return }
        try? device.lockForConfiguration()
        if value < 0 {
            device.exposureMode = .continuousAutoExposure
        } else {
            let clamped = max(device.activeFormat.minISO, min(value, device.activeFormat.maxISO))
            device.setExposureModeCustom(duration: AVCaptureDevice.currentExposureDuration, iso: clamped) { _ in }
        }
        device.unlockForConfiguration()
    }
}
