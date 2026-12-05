package com.abridge.cam

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.SurfaceTexture
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.util.Log
import android.util.Range
import android.util.Size
import android.view.Surface
import java.io.BufferedReader
import java.io.DataOutputStream
import java.io.InputStreamReader
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.abs

/**
 * Hardware Camera2 -> MediaCodec (H.264 Annex-B) -> USB TCP Server (port 9000).
 * Designed for low-latency, crisp 720p/1080p webcam streaming on Android 8+ devices.
 */
class CameraStreamEngine(
    private val context: Context,
    private val port: Int = 9000,
    private val onStatusChanged: (String) -> Unit,
    private val onVideoSizeChanged: (Int, Int, Int) -> Unit = { _, _, _ -> }
) {
    companion object {
        private const val TAG = "AbridgeEngine"
        private const val MIME_AVC = MediaFormat.MIMETYPE_VIDEO_AVC
    }

    @Volatile var lensFacing: Int = CameraCharacteristics.LENS_FACING_BACK
        private set
    @Volatile var targetWidth: Int = 1280
        private set
    @Volatile var targetHeight: Int = 720
        private set
    @Volatile var sensorOrientation: Int = 90
        private set
    @Volatile var torchEnabled: Boolean = false
        private set
    @Volatile var isClientConnected: Boolean = false
        private set

    private val running = AtomicBoolean(false)
    private var previewSurface: Surface? = null

    private var cameraThread: HandlerThread? = null
    private var cameraHandler: Handler? = null
    private var cameraDevice: CameraDevice? = null
    private var captureSession: CameraCaptureSession? = null
    private var previewRequestBuilder: CaptureRequest.Builder? = null

    private var encoder: MediaCodec? = null
    private var encoderSurface: Surface? = null
    private var encoderThread: Thread? = null

    private var serverSocket: ServerSocket? = null
    private var serverThread: Thread? = null

    private val clientLock = Any()
    private var clientSocket: Socket? = null
    private var clientOut: DataOutputStream? = null

    @Volatile private var codecConfigPacket: ByteArray? = null

    fun setPreviewSurface(surface: Surface?) {
        previewSurface = surface
        if (running.get()) {
            cameraHandler?.post { restartCameraSession() }
        }
    }

    fun start() {
        if (!running.compareAndSet(false, true)) return

        cameraThread = HandlerThread("AbridgeCamera").apply { start() }
        cameraHandler = Handler(cameraThread!!.looper)

        startTcpServer()
        cameraHandler?.post { openCameraAndEncoder() }
    }

    fun stop() {
        if (!running.compareAndSet(true, false)) return

        closeClient()
        try {
            serverSocket?.close()
        } catch (_: Exception) {
        }
        serverSocket = null
        serverThread?.interrupt()
        serverThread = null

        stopCameraAndEncoder()

        cameraThread?.quitSafely()
        cameraThread = null
        cameraHandler = null
        updateStatus("Stopped")
    }

    fun toggleCamera() {
        lensFacing = if (lensFacing == CameraCharacteristics.LENS_FACING_BACK) {
            CameraCharacteristics.LENS_FACING_FRONT
        } else {
            CameraCharacteristics.LENS_FACING_BACK
        }
        if (lensFacing == CameraCharacteristics.LENS_FACING_FRONT) {
            torchEnabled = false
        }
        if (running.get()) {
            cameraHandler?.post { restartPipeline() }
        }
    }

    fun setResolution(width: Int, height: Int) {
        if (targetWidth == width && targetHeight == height) return
        targetWidth = width
        targetHeight = height
        if (running.get()) {
            cameraHandler?.post { restartPipeline() }
        }
    }

    fun toggleTorch(): Boolean {
        if (lensFacing != CameraCharacteristics.LENS_FACING_BACK) {
            torchEnabled = false
            return false
        }
        torchEnabled = !torchEnabled
        applyCaptureSettings()
        return torchEnabled
    }

    fun requestKeyFrame() {
        try {
            val params = Bundle().apply {
                putInt(MediaCodec.PARAMETER_KEY_REQUEST_SYNC_FRAME, 0)
            }
            encoder?.setParameters(params)
        } catch (e: Exception) {
            Log.w(TAG, "requestKeyFrame failed: ${e.message}")
        }
    }

    private fun restartPipeline() {
        stopCameraAndEncoder()
        if (running.get()) {
            openCameraAndEncoder()
        }
    }

    private fun startTcpServer() {
        serverThread = Thread({
            try {
                val ss = ServerSocket(port, 2, InetAddress.getByName("127.0.0.1"))
                ss.reuseAddress = true
                serverSocket = ss
                updateStatus("Ready on USB :$port (Waiting for PC)")

                while (running.get()) {
                    val sock = try {
                        ss.accept()
                    } catch (_: Exception) {
                        break
                    }
                    sock.tcpNoDelay = true
                    sock.sendBufferSize = 512 * 1024

                    synchronized(clientLock) {
                        closeClientLocked()
                        clientSocket = sock
                        clientOut = DataOutputStream(sock.getOutputStream())
                        isClientConnected = true
                    }

                    updateStatus("LIVE ${targetWidth}x${targetHeight} H.264 over USB")

                    // Send cached SPS/PPS immediately and request a fresh IDR keyframe.
                    codecConfigPacket?.let { sendPacket(it) }
                    requestKeyFrame()

                    // Listen for newline-delimited control commands from the PC.
                    startControlReader(sock)
                }
            } catch (e: Exception) {
                if (running.get()) {
                    Log.e(TAG, "TCP server error", e)
                    updateStatus("TCP error: ${e.message}")
                }
            }
        }, "AbridgeTcpServer").apply { start() }
    }

    private fun startControlReader(sock: Socket) {
        Thread({
            try {
                val reader = BufferedReader(InputStreamReader(sock.getInputStream()))
                while (running.get() && !sock.isClosed) {
                    val line = reader.readLine() ?: break
                    handleControlCommand(line.trim())
                }
            } catch (_: Exception) {
            } finally {
                synchronized(clientLock) {
                    if (clientSocket === sock) {
                        closeClientLocked()
                        updateStatus("Ready on USB :$port (Waiting for PC)")
                    }
                }
            }
        }, "AbridgeControlReader").start()
    }

    private fun handleControlCommand(cmd: String) {
        when {
            cmd.equals("CAMERA:BACK", ignoreCase = true) -> {
                if (lensFacing != CameraCharacteristics.LENS_FACING_BACK) toggleCamera()
            }
            cmd.equals("CAMERA:FRONT", ignoreCase = true) -> {
                if (lensFacing != CameraCharacteristics.LENS_FACING_FRONT) toggleCamera()
            }
            cmd.equals("RES:720P", ignoreCase = true) || cmd.equals("RES:1280x720", ignoreCase = true) -> {
                setResolution(1280, 720)
            }
            cmd.equals("RES:1080P", ignoreCase = true) || cmd.equals("RES:1920x1080", ignoreCase = true) -> {
                setResolution(1920, 1080)
            }
            cmd.equals("TORCH:ON", ignoreCase = true) -> {
                if (!torchEnabled) toggleTorch()
            }
            cmd.equals("TORCH:OFF", ignoreCase = true) -> {
                if (torchEnabled) toggleTorch()
            }
            cmd.equals("KEYFRAME", ignoreCase = true) -> {
                requestKeyFrame()
            }
        }
    }

    @SuppressLint("MissingPermission")
    private fun openCameraAndEncoder() {
        val manager = context.getSystemService(Context.CAMERA_SERVICE) as CameraManager
        val cameraId = findCameraId(manager, lensFacing)
        if (cameraId == null) {
            updateStatus("Error: No camera found")
            return
        }

        val chars = manager.getCameraCharacteristics(cameraId)
        sensorOrientation = chars.get(CameraCharacteristics.SENSOR_ORIENTATION) ?: 90
        val map = chars.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)
        val supported = map?.getOutputSizes(SurfaceTexture::class.java)?.toList().orEmpty()
        val chosen = chooseBestSize(supported, targetWidth, targetHeight)
        targetWidth = chosen.width
        targetHeight = chosen.height
        onVideoSizeChanged(targetWidth, targetHeight, sensorOrientation)

        try {
            setupEncoder(targetWidth, targetHeight)
        } catch (e: Exception) {
            Log.e(TAG, "Encoder setup failed", e)
            updateStatus("Encoder error: ${e.message}")
            return
        }

        try {
            manager.openCamera(
                cameraId,
                object : CameraDevice.StateCallback() {
                    override fun onOpened(camera: CameraDevice) {
                        if (!running.get()) {
                            camera.close()
                            return
                        }
                        cameraDevice = camera
                        createCaptureSession(camera, chars)
                    }

                    override fun onDisconnected(camera: CameraDevice) {
                        camera.close()
                        cameraDevice = null
                    }

                    override fun onError(camera: CameraDevice, error: Int) {
                        camera.close()
                        cameraDevice = null
                        updateStatus("Camera error ($error)")
                    }
                },
                cameraHandler
            )
        } catch (e: Exception) {
            Log.e(TAG, "openCamera failed", e)
            updateStatus("Camera open failed: ${e.message}")
        }
    }

    private fun setupEncoder(width: Int, height: Int) {
        val bitrate = if (width >= 1920) 10_000_000 else 6_000_000
        val format = MediaFormat.createVideoFormat(MIME_AVC, width, height).apply {
            setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface)
            setInteger(MediaFormat.KEY_BIT_RATE, bitrate)
            setInteger(MediaFormat.KEY_FRAME_RATE, 30)
            setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1)
        }

        val codec = MediaCodec.createEncoderByType(MIME_AVC)
        codec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
        val surface = codec.createInputSurface()
        codec.start()

        encoder = codec
        encoderSurface = surface
        codecConfigPacket = null

        encoderThread = Thread({ drainEncoderLoop(codec) }, "AbridgeEncoderDrain").apply { start() }
    }

    private fun drainEncoderLoop(codec: MediaCodec) {
        val info = MediaCodec.BufferInfo()
        while (running.get() && encoder === codec) {
            val outIndex = try {
                codec.dequeueOutputBuffer(info, 25_000)
            } catch (_: Exception) {
                break
            }

            if (outIndex >= 0) {
                try {
                    val buf = codec.getOutputBuffer(outIndex)
                    if (buf != null && info.size > 0) {
                        buf.position(info.offset)
                        buf.limit(info.offset + info.size)
                        val data = ByteArray(info.size)
                        buf.get(data)

                        if ((info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG) != 0) {
                            codecConfigPacket = data
                        }
                        sendPacket(data)
                    }
                } finally {
                    try {
                        codec.releaseOutputBuffer(outIndex, false)
                    } catch (_: Exception) {
                        break
                    }
                }
            }
        }
    }

    private fun sendPacket(data: ByteArray) {
        synchronized(clientLock) {
            val out = clientOut ?: return
            try {
                out.writeInt(data.size)
                out.write(data)
                out.flush()
            } catch (_: Exception) {
                closeClientLocked()
                updateStatus("Ready on USB :$port (Waiting for PC)")
            }
        }
    }

    private fun restartCameraSession() {
        val cam = cameraDevice ?: return
        val manager = context.getSystemService(Context.CAMERA_SERVICE) as CameraManager
        val chars = try {
            manager.getCameraCharacteristics(cam.id)
        } catch (_: Exception) {
            return
        }
        try {
            captureSession?.close()
            captureSession = null
        } catch (_: Exception) {
        }
        createCaptureSession(cam, chars)
    }

    @Suppress("DEPRECATION")
    private fun createCaptureSession(camera: CameraDevice, chars: CameraCharacteristics) {
        val encSurf = encoderSurface ?: return
        val surfaces = mutableListOf(encSurf)
        previewSurface?.takeIf { it.isValid }?.let { surfaces.add(it) }

        try {
            val builder = camera.createCaptureRequest(CameraDevice.TEMPLATE_RECORD).apply {
                addTarget(encSurf)
                previewSurface?.takeIf { it.isValid }?.let { addTarget(it) }

                set(CaptureRequest.CONTROL_MODE, CaptureRequest.CONTROL_MODE_AUTO)
                set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_VIDEO)
                set(CaptureRequest.CONTROL_AE_MODE, CaptureRequest.CONTROL_AE_MODE_ON)
                set(CaptureRequest.CONTROL_AWB_MODE, CaptureRequest.CONTROL_AWB_MODE_AUTO)
                set(
                    CaptureRequest.FLASH_MODE,
                    if (torchEnabled) CaptureRequest.FLASH_MODE_TORCH else CaptureRequest.FLASH_MODE_OFF
                )

                val fpsRanges = chars.get(CameraCharacteristics.CONTROL_AE_AVAILABLE_TARGET_FPS_RANGES)
                val bestFps = fpsRanges
                    ?.filter { it.upper <= 30 }
                    ?.maxWithOrNull(compareBy<Range<Int>> { it.upper }.thenBy { it.lower })
                if (bestFps != null) {
                    set(CaptureRequest.CONTROL_AE_TARGET_FPS_RANGE, bestFps)
                }
            }
            previewRequestBuilder = builder

            camera.createCaptureSession(
                surfaces,
                object : CameraCaptureSession.StateCallback() {
                    override fun onConfigured(session: CameraCaptureSession) {
                        if (!running.get() || cameraDevice == null) {
                            session.close()
                            return
                        }
                        captureSession = session
                        applyCaptureSettings()
                        val msg = if (isClientConnected) {
                            "LIVE ${targetWidth}x${targetHeight} H.264 over USB"
                        } else {
                            "Ready on USB :$port (${targetWidth}x${targetHeight})"
                        }
                        updateStatus(msg)
                    }

                    override fun onConfigureFailed(session: CameraCaptureSession) {
                        updateStatus("Camera session configure failed")
                    }
                },
                cameraHandler
            )
        } catch (e: Exception) {
            Log.e(TAG, "createCaptureSession failed", e)
            updateStatus("Session error: ${e.message}")
        }
    }

    private fun applyCaptureSettings() {
        val session = captureSession ?: return
        val builder = previewRequestBuilder ?: return
        try {
            builder.set(
                CaptureRequest.FLASH_MODE,
                if (torchEnabled) CaptureRequest.FLASH_MODE_TORCH else CaptureRequest.FLASH_MODE_OFF
            )
            session.setRepeatingRequest(builder.build(), null, cameraHandler)
        } catch (e: Exception) {
            Log.w(TAG, "applyCaptureSettings failed: ${e.message}")
        }
    }

    private fun stopCameraAndEncoder() {
        try {
            captureSession?.close()
        } catch (_: Exception) {
        }
        captureSession = null

        try {
            cameraDevice?.close()
        } catch (_: Exception) {
        }
        cameraDevice = null

        val codec = encoder
        encoder = null
        try {
            codec?.stop()
        } catch (_: Exception) {
        }
        try {
            codec?.release()
        } catch (_: Exception) {
        }

        encoderThread?.join(500)
        encoderThread = null

        try {
            encoderSurface?.release()
        } catch (_: Exception) {
        }
        encoderSurface = null
    }

    private fun closeClient() {
        synchronized(clientLock) {
            closeClientLocked()
        }
    }

    private fun closeClientLocked() {
        isClientConnected = false
        try {
            clientOut?.close()
        } catch (_: Exception) {
        }
        try {
            clientSocket?.close()
        } catch (_: Exception) {
        }
        clientOut = null
        clientSocket = null
    }

    private fun findCameraId(manager: CameraManager, facing: Int): String? {
        for (id in manager.cameraIdList) {
            val chars = manager.getCameraCharacteristics(id)
            if (chars.get(CameraCharacteristics.LENS_FACING) == facing) {
                return id
            }
        }
        return manager.cameraIdList.firstOrNull()
    }

    private fun chooseBestSize(sizes: List<Size>, desiredW: Int, desiredH: Int): Size {
        if (sizes.isEmpty()) return Size(desiredW, desiredH)
        return sizes.minByOrNull { s ->
            abs(s.width - desiredW) + abs(s.height - desiredH)
        } ?: Size(desiredW, desiredH)
    }

    private fun updateStatus(status: String) {
        onStatusChanged(status)
    }
}
