import SwiftUI
import AVFoundation
import UIKit

struct ContentView: View {
    @ObservedObject var camera: CameraEngine
    @ObservedObject var recorder: CinemaRecorder
    @ObservedObject var server: UsbProtocolServer

    @State private var showManualDrawer: Bool = false

    private var formattedDuration: String {
        let total = Int(recorder.recordingDuration)
        let mm = total / 60
        let ss = total % 60
        return String(format: "%02d:%02d", mm, ss)
    }

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()

            CameraPreviewView(session: camera.session) { devicePoint in
                camera.setFocus(point: devicePoint, auto: true)
            }
            .ignoresSafeArea()

            VStack(spacing: 0) {
                // Top telemetry bar
                HStack(spacing: 10) {
                    HStack(spacing: 6) {
                        Circle()
                            .fill(server.isClientConnected ? Color.green : Color.orange)
                            .frame(width: 8, height: 8)
                        Text(server.isClientConnected ? "USB EN VIVO" : "MODO LOCAL")
                            .font(.system(size: 11, weight: .bold, design: .monospaced))
                            .foregroundColor(.white)
                    }
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .background(Color.black.opacity(0.68))
                    .cornerRadius(8)

                    Text("\(camera.currentWidth)x\(camera.currentHeight) \(Int(camera.currentFPS))fps")
                        .font(.system(size: 11, weight: .semibold, design: .monospaced))
                        .foregroundColor(.white)
                        .padding(.horizontal, 10)
                        .padding(.vertical, 6)
                        .background(Color.black.opacity(0.68))
                        .cornerRadius(8)

                    if camera.supportsDisplayP3 {
                        Text("P3")
                            .font(.system(size: 10, weight: .bold, design: .monospaced))
                            .foregroundColor(.cyan)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 6)
                            .background(Color.black.opacity(0.68))
                            .cornerRadius(6)
                    }

                    if camera.supports10Bit {
                        Text("10b")
                            .font(.system(size: 10, weight: .bold, design: .monospaced))
                            .foregroundColor(.yellow)
                            .padding(.horizontal, 6)
                            .padding(.vertical, 6)
                            .background(Color.black.opacity(0.68))
                            .cornerRadius(6)
                    }

                    Spacer()

                    Text(camera.thermalLabel.uppercased())
                        .font(.system(size: 10, weight: .bold, design: .monospaced))
                        .foregroundColor(camera.thermalLabel == "Nominal" ? .green : .orange)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 6)
                        .background(Color.black.opacity(0.68))
                        .cornerRadius(6)

                    Button(action: { camera.blackoutEnabled = true }) {
                        Text("OLED OFF")
                            .font(.system(size: 10, weight: .bold, design: .monospaced))
                            .foregroundColor(.white.opacity(0.85))
                            .padding(.horizontal, 8)
                            .padding(.vertical, 6)
                            .background(Color.black.opacity(0.68))
                            .cornerRadius(6)
                    }
                }
                .padding(.top, 18)
                .padding(.horizontal, 16)

                if !recorder.lastStatusMessage.isEmpty || !camera.photoStatusMessage.isEmpty {
                    HStack {
                        Text(recorder.isRecording
                             ? "REC \(formattedDuration)  \(recorder.lastStatusMessage)"
                             : (camera.photoStatusMessage.isEmpty ? recorder.lastStatusMessage : camera.photoStatusMessage))
                            .font(.system(size: 11, weight: .medium, design: .monospaced))
                            .foregroundColor(recorder.isRecording ? .red : .white)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 4)
                            .background(Color.black.opacity(0.65))
                            .cornerRadius(6)
                        Spacer()
                    }
                    .padding(.top, 8)
                    .padding(.horizontal, 16)
                }

                Spacer()

                if showManualDrawer {
                    manualControlsBar
                        .padding(.horizontal, 16)
                        .padding(.bottom, 8)
                }

                // Bottom cinema control dock
                VStack(spacing: 10) {
                    // Format selector strip
                    HStack(spacing: 8) {
                        ForEach(CinemaPreset.allCases) { preset in
                            Button(action: { camera.selectPreset(preset) }) {
                                Text(preset.rawValue)
                                    .font(.system(size: 11, weight: .bold, design: .monospaced))
                                    .foregroundColor(camera.selectedPreset == preset ? .black : .white)
                                    .padding(.horizontal, 10)
                                    .padding(.vertical, 6)
                                    .background(camera.selectedPreset == preset ? Color.yellow : Color.white.opacity(0.14))
                                    .cornerRadius(6)
                            }
                        }
                        Spacer()
                        Button(action: { camera.setShutter180(enabled: !camera.shutter180Locked) }) {
                            Text("180°")
                                .font(.system(size: 11, weight: .bold, design: .monospaced))
                                .foregroundColor(camera.shutter180Locked ? .black : .white)
                                .padding(.horizontal, 10)
                                .padding(.vertical, 6)
                                .background(camera.shutter180Locked ? Color.orange : Color.white.opacity(0.14))
                                .cornerRadius(6)
                        }
                        Button(action: { camera.setStabilization(enabled: !camera.stabilizationEnabled) }) {
                            Text("ESTAB")
                                .font(.system(size: 11, weight: .bold, design: .monospaced))
                                .foregroundColor(camera.stabilizationEnabled ? .black : .white)
                                .padding(.horizontal, 10)
                                .padding(.vertical, 6)
                                .background(camera.stabilizationEnabled ? Color.cyan : Color.white.opacity(0.14))
                                .cornerRadius(6)
                        }
                    }

                    // Action row: Manual drawer | RAW DNG | REC | Flip | Torch
                    HStack(spacing: 18) {
                        Button(action: { showManualDrawer.toggle() }) {
                            Text("PRO ISP")
                                .font(.system(size: 12, weight: .bold, design: .monospaced))
                                .foregroundColor(showManualDrawer ? .black : .white)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 10)
                                .background(showManualDrawer ? Color.white : Color.white.opacity(0.16))
                                .cornerRadius(8)
                        }

                        Button(action: { camera.captureRawPhoto() }) {
                            Text(camera.supportsRawDNG ? "RAW DNG" : "HEIF")
                                .font(.system(size: 12, weight: .bold, design: .monospaced))
                                .foregroundColor(.white)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 10)
                                .background(Color.white.opacity(0.16))
                                .cornerRadius(8)
                        }

                        Spacer()

                        Button(action: { camera.toggleRecording() }) {
                            ZStack {
                                Circle()
                                    .stroke(Color.white, lineWidth: 3)
                                    .frame(width: 62, height: 62)
                                if recorder.isRecording {
                                    RoundedRectangle(cornerRadius: 6)
                                        .fill(Color.red)
                                        .frame(width: 24, height: 24)
                                } else {
                                    Circle()
                                        .fill(Color.red)
                                        .frame(width: 48, height: 48)
                                }
                            }
                        }

                        Spacer()

                        Button(action: { camera.flipCamera() }) {
                            Text("FLIP")
                                .font(.system(size: 12, weight: .bold, design: .monospaced))
                                .foregroundColor(.white)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 10)
                                .background(Color.white.opacity(0.16))
                                .cornerRadius(8)
                        }

                        Button(action: { camera.setTorch(enabled: !camera.isTorchOn) }) {
                            Text(camera.isTorchOn ? "LUZ ON" : "LUZ")
                                .font(.system(size: 12, weight: .bold, design: .monospaced))
                                .foregroundColor(camera.isTorchOn ? .black : .white)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 10)
                                .background(camera.isTorchOn ? Color.yellow : Color.white.opacity(0.16))
                                .cornerRadius(8)
                        }
                    }
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 12)
                .background(Color.black.opacity(0.72))
            }

            if camera.blackoutEnabled {
                Color.black
                    .ignoresSafeArea()
                    .onTapGesture(count: 2) {
                        camera.blackoutEnabled = false
                    }
                    .overlay(
                        VStack(spacing: 8) {
                            Text(recorder.isRecording ? "REC \(formattedDuration)" : "MODO AHORRO TERMICO")
                                .font(.system(size: 12, weight: .bold, design: .monospaced))
                                .foregroundColor(recorder.isRecording ? Color.red.opacity(0.45) : Color.white.opacity(0.2))
                            Text("Doble toque para encender pantalla")
                                .font(.system(size: 10, design: .monospaced))
                                .foregroundColor(Color.white.opacity(0.18))
                        }
                    )
            }
        }
    }

    private var manualControlsBar: some View {
        VStack(spacing: 8) {
            HStack(spacing: 10) {
                Text("ISO")
                    .font(.system(size: 10, weight: .bold, design: .monospaced))
                    .foregroundColor(.white)
                    .frame(width: 40, alignment: .leading)
                Slider(value: Binding(
                    get: { camera.isoValue < 0 ? 100 : camera.isoValue },
                    set: { camera.setISO(value: $0) }
                ), in: 25...1600)
                Button("AUTO") { camera.setISO(value: -1) }
                    .font(.system(size: 9, weight: .bold, design: .monospaced))
                    .foregroundColor(.yellow)
            }
            HStack(spacing: 10) {
                Text("EV")
                    .font(.system(size: 10, weight: .bold, design: .monospaced))
                    .foregroundColor(.white)
                    .frame(width: 40, alignment: .leading)
                Slider(value: Binding(
                    get: { camera.evBias },
                    set: { camera.setExposureBias($0) }
                ), in: -2.0...2.0)
                Text(String(format: "%+.1f", camera.evBias))
                    .font(.system(size: 9, design: .monospaced))
                    .foregroundColor(.white)
                    .frame(width: 34)
            }
            HStack(spacing: 10) {
                Text("WB K")
                    .font(.system(size: 10, weight: .bold, design: .monospaced))
                    .foregroundColor(.white)
                    .frame(width: 40, alignment: .leading)
                Slider(value: Binding(
                    get: { camera.wbKelvin < 0 ? 5200 : camera.wbKelvin },
                    set: { camera.setWhiteBalance(kelvin: $0, tint: camera.wbTint) }
                ), in: 2800...8000)
                Button("AWB") { camera.setWhiteBalance(kelvin: -1, tint: 0) }
                    .font(.system(size: 9, weight: .bold, design: .monospaced))
                    .foregroundColor(.cyan)
            }
            HStack(spacing: 10) {
                Text("FOCO")
                    .font(.system(size: 10, weight: .bold, design: .monospaced))
                    .foregroundColor(.white)
                    .frame(width: 40, alignment: .leading)
                Slider(value: Binding(
                    get: { camera.focusPosition },
                    set: { camera.setManualLensPosition(distance: $0) }
                ), in: 0.0...1.0)
                Button(camera.isAFlocked ? "AF" : "LOCK") {
                    camera.setFocusLock(locked: !camera.isAFlocked)
                }
                .font(.system(size: 9, weight: .bold, design: .monospaced))
                .foregroundColor(.green)
            }
        }
        .padding(12)
        .background(Color.black.opacity(0.78))
        .cornerRadius(10)
    }
}

struct CameraPreviewView: UIViewRepresentable {
    let session: AVCaptureSession
    var onTapDevicePoint: ((CGPoint) -> Void)? = nil

    func makeCoordinator() -> Coordinator {
        Coordinator(onTapDevicePoint: onTapDevicePoint)
    }

    func makeUIView(context: Context) -> PreviewHostView {
        let view = PreviewHostView()
        view.previewLayer.session = session
        view.previewLayer.videoGravity = .resizeAspectFill
        let tap = UITapGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.handleTap(_:)))
        view.addGestureRecognizer(tap)
        return view
    }

    func updateUIView(_ uiView: PreviewHostView, context: Context) {
        context.coordinator.onTapDevicePoint = onTapDevicePoint
    }

    final class Coordinator: NSObject {
        var onTapDevicePoint: ((CGPoint) -> Void)?

        init(onTapDevicePoint: ((CGPoint) -> Void)?) {
            self.onTapDevicePoint = onTapDevicePoint
        }

        @objc func handleTap(_ gesture: UITapGestureRecognizer) {
            guard let host = gesture.view as? PreviewHostView else { return }
            let layerPt = gesture.location(in: host)
            let devicePt = host.previewLayer.captureDevicePointConverted(fromLayerPoint: layerPt)
            onTapDevicePoint?(devicePt)
        }
    }
}

final class PreviewHostView: UIView {
    override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
    var previewLayer: AVCaptureVideoPreviewLayer { layer as! AVCaptureVideoPreviewLayer }
}
