import SwiftUI
import AVFoundation

struct ContentView: View {
    @ObservedObject var camera: CameraEngine
    @ObservedObject var server: UsbProtocolServer

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()

            CameraPreviewView(session: camera.session)
                .ignoresSafeArea()

            VStack {
                HStack {
                    HStack(spacing: 8) {
                        Circle()
                            .fill(server.isClientConnected ? Color.green : Color.orange)
                            .frame(width: 10, height: 10)
                        Text(server.isClientConnected ? "CONECTADO A OBS (4K HEVC)" : "ESPERANDO CONEXION USB...")
                            .font(.system(size: 12, weight: .bold, design: .monospaced))
                            .foregroundColor(.white)
                    }
                    .padding(.horizontal, 14)
                    .padding(.vertical, 8)
                    .background(Color.black.opacity(0.75))
                    .cornerRadius(20)

                    Spacer()

                    if camera.isTorchOn {
                        Image(systemName: "flashlight.on.fill")
                            .foregroundColor(.yellow)
                            .padding(8)
                            .background(Color.black.opacity(0.6))
                            .clipShape(Circle())
                    }
                }
                .padding(.top, 40)
                .padding(.horizontal, 20)

                Spacer()

                HStack {
                    Text("iPhone Studio Camera • by Moncayo")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundColor(.white.opacity(0.8))
                    Spacer()
                    Text("USB 4699 | VT HEVC")
                        .font(.system(size: 12, design: .monospaced))
                        .foregroundColor(.white.opacity(0.6))
                }
                .padding(.horizontal, 20)
                .padding(.bottom, 24)
            }
        }
    }
}

struct CameraPreviewView: UIViewRepresentable {
    let session: AVCaptureSession

    func makeUIView(context: Context) -> UIView {
        let view = UIView(frame: UIScreen.main.bounds)
        let previewLayer = AVCaptureVideoPreviewLayer(session: session)
        previewLayer.frame = view.frame
        previewLayer.videoGravity = .resizeAspectFill
        view.layer.addSublayer(previewLayer)
        return view
    }

    func updateUIView(_ uiView: UIView, context: Context) {}
}
