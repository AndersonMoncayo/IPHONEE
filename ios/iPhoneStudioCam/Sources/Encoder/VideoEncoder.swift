import Foundation
import VideoToolbox
import CoreMedia

public final class VideoEncoder {
    private var session: VTCompressionSession?
    private let queue = DispatchQueue(label: "com.studio.video.encoder", qos: .userInteractive)
    private var activeCodec: CMVideoCodecType = kCMVideoCodecType_HEVC
    private var forceNextIDR: Bool = false

    public var onEncodedPacket: ((Data, Bool) -> Void)?

    public init(
        width: Int32 = 1920,
        height: Int32 = 1080,
        codec: CMVideoCodecType = kCMVideoCodecType_HEVC,
        fps: Int32 = 60,
        bitrateMbps: Int = 25
    ) {
        reconfigure(width: width, height: height, codec: codec, fps: fps, bitrateMbps: bitrateMbps)
    }

    public func reconfigure(width: Int32, height: Int32, codec: CMVideoCodecType, fps: Int32, bitrateMbps: Int = 25) {
        queue.sync {
            if let existing = session {
                VTCompressionSessionInvalidate(existing)
                session = nil
            }
            activeCodec = codec
            forceNextIDR = true
            setupSession(width: width, height: height, codec: codec, fps: fps, bitrateMbps: bitrateMbps)
        }
    }

    public func forceKeyframe() {
        queue.async { [weak self] in
            self?.forceNextIDR = true
        }
    }

    private func setupSession(width: Int32, height: Int32, codec: CMVideoCodecType, fps: Int32, bitrateMbps: Int) {
        let callback: VTCompressionOutputCallback = { outputCallbackRefCon, _, status, _, sampleBuffer in
            guard status == noErr, let sampleBuffer = sampleBuffer, let refCon = outputCallbackRefCon else { return }
            let encoder = Unmanaged<VideoEncoder>.fromOpaque(refCon).takeUnretainedValue()
            encoder.handleEncodedBuffer(sampleBuffer: sampleBuffer)
        }

        let ref = UnsafeMutableRawPointer(Unmanaged.passUnretained(self).toOpaque())
        var newSession: VTCompressionSession?
        let status = VTCompressionSessionCreate(
            allocator: kCFAllocatorDefault,
            width: width,
            height: height,
            codecType: codec,
            encoderSpecification: nil,
            imageBufferAttributes: nil,
            compressedDataAllocator: nil,
            outputCallback: callback,
            refcon: ref,
            compressionSessionOut: &newSession
        )
        guard status == noErr, let s = newSession else { return }

        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_RealTime, value: kCFBooleanTrue)
        // Zero B-frames for minimal latency (Fast_MACScreen2Win pattern)
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_AllowFrameReordering, value: kCFBooleanFalse)
        let profile = (codec == kCMVideoCodecType_HEVC)
            ? kVTProfileLevel_HEVC_Main_AutoLevel
            : kVTProfileLevel_H264_High_AutoLevel
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_ProfileLevel, value: profile)
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_ExpectedFrameRate, value: fps as CFNumber)
        let safeBitrate = max(6, min(35, bitrateMbps)) * 1_000_000
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_AverageBitRate, value: safeBitrate as CFNumber)
        let maxInterval = fps
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_MaxKeyFrameInterval, value: maxInterval as CFNumber)
        VTSessionSetProperty(s, key: kVTCompressionPropertyKey_MaxKeyFrameIntervalDuration, value: 1.0 as CFNumber)
        VTCompressionSessionPrepareToEncodeFrames(s)
        session = s
    }

    public func encode(sampleBuffer: CMSampleBuffer) {
        queue.async { [weak self] in
            guard let self = self,
                  let s = self.session,
                  let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }
            let pts = CMSampleBufferGetPresentationTimeStamp(sampleBuffer)
            var frameProps: CFDictionary? = nil
            if self.forceNextIDR {
                self.forceNextIDR = false
                frameProps = [kVTEncodeFrameOptionKey_ForceKeyFrame: kCFBooleanTrue!] as CFDictionary
            }
            VTCompressionSessionEncodeFrame(
                s,
                imageBuffer: pixelBuffer,
                presentationTimeStamp: pts,
                duration: .invalid,
                frameProperties: frameProps,
                sourceFrameRefcon: nil,
                infoFlagsOut: nil
            )
        }
    }

    private func handleEncodedBuffer(sampleBuffer: CMSampleBuffer) {
        let isKeyframe = isSampleBufferKeyframe(sampleBuffer)
        let startCode = Data([0x00, 0x00, 0x00, 0x01])
        var annexB = Data()

        if isKeyframe, let formatDesc = CMSampleBufferGetFormatDescription(sampleBuffer) {
            if activeCodec == kCMVideoCodecType_HEVC {
                var paramCount = 0
                CMVideoFormatDescriptionGetHEVCParameterSetAtIndex(
                    formatDesc, parameterSetIndex: 0,
                    parameterSetPointerOut: nil, parameterSetSizeOut: nil,
                    parameterSetCountOut: &paramCount, nalUnitHeaderLengthOut: nil
                )
                for i in 0..<paramCount {
                    var ptr: UnsafePointer<UInt8>?
                    var size = 0
                    let st = CMVideoFormatDescriptionGetHEVCParameterSetAtIndex(
                        formatDesc, parameterSetIndex: i,
                        parameterSetPointerOut: &ptr, parameterSetSizeOut: &size,
                        parameterSetCountOut: nil, nalUnitHeaderLengthOut: nil
                    )
                    if st == noErr, let p = ptr, size > 0 {
                        annexB.append(startCode)
                        annexB.append(p, count: size)
                    }
                }
            } else {
                var paramCount = 0
                CMVideoFormatDescriptionGetH264ParameterSetAtIndex(
                    formatDesc, parameterSetIndex: 0,
                    parameterSetPointerOut: nil, parameterSetSizeOut: nil,
                    parameterSetCountOut: &paramCount, nalUnitHeaderLengthOut: nil
                )
                for i in 0..<paramCount {
                    var ptr: UnsafePointer<UInt8>?
                    var size = 0
                    let st = CMVideoFormatDescriptionGetH264ParameterSetAtIndex(
                        formatDesc, parameterSetIndex: i,
                        parameterSetPointerOut: &ptr, parameterSetSizeOut: &size,
                        parameterSetCountOut: nil, nalUnitHeaderLengthOut: nil
                    )
                    if st == noErr, let p = ptr, size > 0 {
                        annexB.append(startCode)
                        annexB.append(p, count: size)
                    }
                }
            }
        }

        // Convert AVCC/HVCC 4-byte length-prefixed NALUs into Annex-B start-code stream
        guard let dataBuffer = CMSampleBufferGetDataBuffer(sampleBuffer) else { return }
        var totalLength = 0
        var dataPointer: UnsafeMutablePointer<Int8>?
        guard CMBlockBufferGetDataPointer(
            dataBuffer,
            atOffset: 0,
            lengthAtOffsetOut: nil,
            totalLengthOut: &totalLength,
            dataPointerOut: &dataPointer
        ) == kCMBlockBufferNoErr, let basePtr = dataPointer else { return }

        var offset = 0
        while offset + 4 <= totalLength {
            var naluLenBig: UInt32 = 0
            memcpy(&naluLenBig, basePtr.advanced(by: offset), 4)
            let naluLen = Int(UInt32(bigEndian: naluLenBig))
            offset += 4
            guard naluLen > 0, offset + naluLen <= totalLength else { break }
            annexB.append(startCode)
            annexB.append(UnsafeRawPointer(basePtr.advanced(by: offset)).assumingMemoryBound(to: UInt8.self), count: naluLen)
            offset += naluLen
        }

        if !annexB.isEmpty {
            onEncodedPacket?(annexB, isKeyframe)
        }
    }

    private func isSampleBufferKeyframe(_ sampleBuffer: CMSampleBuffer) -> Bool {
        guard let attachments = CMSampleBufferGetSampleAttachmentsArray(sampleBuffer, createIfNecessary: false) as? [[CFString: Any]],
              let first = attachments.first else { return true }
        let notSync = first[kCMSampleAttachmentKey_NotSync] as? Bool ?? false
        return !notSync
    }

    deinit {
        if let s = session {
            VTCompressionSessionInvalidate(s)
        }
    }
}
