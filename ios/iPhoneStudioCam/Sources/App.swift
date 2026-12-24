import SwiftUI

@main
struct iPhoneStudioCamApp: App {
    @StateObject private var camera = CameraEngine()
    @StateObject private var server = UsbProtocolServer()

    var body: some Scene {
        WindowGroup {
            ContentView(camera: camera, recorder: camera.recorder, server: server)
                .onAppear {
                    server.start(camera: camera)
                    camera.startSession()
                }
                .onDisappear {
                    camera.stopSession()
                    server.stop()
                }
        }
    }
}
