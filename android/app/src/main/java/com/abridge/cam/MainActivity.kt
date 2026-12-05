package com.abridge.cam

import android.Manifest
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.SurfaceTexture
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.hardware.camera2.CameraCharacteristics
import android.os.Build
import android.os.Bundle
import android.os.IBinder
import android.view.Gravity
import android.view.Surface
import android.view.TextureView
import android.view.View
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat

/**
 * TextureView that strictly preserves camera aspect ratio inside its parent container.
 */
class AspectRatioTextureView(context: Context) : TextureView(context) {
    private var ratioWidth = 9
    private var ratioHeight = 16

    fun setAspectRatio(width: Int, height: Int) {
        if (width <= 0 || height <= 0) return
        ratioWidth = width
        ratioHeight = height
        requestLayout()
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val availW = MeasureSpec.getSize(widthMeasureSpec)
        val availH = MeasureSpec.getSize(heightMeasureSpec)
        if (availW <= 0 || availH <= 0) {
            setMeasuredDimension(availW, availH)
            return
        }

        val targetRatio = ratioWidth.toFloat() / ratioHeight.toFloat()
        val availRatio = availW.toFloat() / availH.toFloat()

        val measuredW: Int
        val measuredH: Int
        if (availRatio > targetRatio) {
            // Container is wider than camera aspect -> constrain by height.
            measuredH = availH
            measuredW = (availH * targetRatio).toInt()
        } else {
            // Container is taller than camera aspect -> constrain by width.
            measuredW = availW
            measuredH = (availW / targetRatio).toInt()
        }
        setMeasuredDimension(measuredW, measuredH)
    }
}

class MainActivity : AppCompatActivity() {

    companion object {
        private const val REQ_PERMISSIONS = 100

        // xivlabs.tech exact design tokens
        private val COLOR_FOREST_DARK = Color.parseColor("#111513")
        private val COLOR_PAPER = Color.parseColor("#FBFAF7")
        private val COLOR_PAPER_SOFT = Color.parseColor("#F4F2EC")
        private val COLOR_BORDER = Color.parseColor("#E2DFD7")
        private val COLOR_INK = Color.parseColor("#141413")
        private val COLOR_MUTED = Color.parseColor("#7A7872")
        private val COLOR_BLUE = Color.parseColor("#3B82F6")
        private val COLOR_RUST = Color.parseColor("#C2410C")
    }

    private lateinit var textureView: AspectRatioTextureView
    private lateinit var statusView: TextView
    private lateinit var statusDot: View
    private lateinit var camBtn: Button
    private lateinit var resBtn: Button
    private lateinit var torchBtn: Button
    private lateinit var dimOverlay: FrameLayout

    private var service: StreamForegroundService? = null
    private var bound = false
    private var previewSurface: Surface? = null

    private val connection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName?, binder: IBinder?) {
            val svc = (binder as StreamForegroundService.LocalBinder).getService()
            service = svc
            bound = true
            svc.statusListener = { status ->
                runOnUiThread { updateStatusUi(status) }
            }
            svc.videoSizeListener = { w, h, orient ->
                runOnUiThread { applyPreviewAspect(w, h, orient) }
            }
            runOnUiThread {
                updateStatusUi(svc.lastStatus)
                svc.engine?.let { eng ->
                    applyPreviewAspect(eng.targetWidth, eng.targetHeight, eng.sensorOrientation)
                }
                refreshButtons()
            }
            previewSurface?.let { svc.engine?.setPreviewSurface(it) }
        }

        override fun onServiceDisconnected(name: ComponentName?) {
            service = null
            bound = false
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = COLOR_FOREST_DARK
        window.navigationBarColor = COLOR_FOREST_DARK
        setContentView(buildUi())

        if (hasRequiredPermissions()) {
            startAndBindService()
        } else {
            val perms = mutableListOf(Manifest.permission.CAMERA)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                perms.add(Manifest.permission.POST_NOTIFICATIONS)
            }
            ActivityCompat.requestPermissions(this, perms.toTypedArray(), REQ_PERMISSIONS)
        }
    }

    override fun onDestroy() {
        if (bound) {
            service?.statusListener = null
            service?.videoSizeListener = null
            service?.engine?.setPreviewSurface(null)
            unbindService(connection)
            bound = false
        }
        previewSurface?.release()
        previewSurface = null
        super.onDestroy()
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQ_PERMISSIONS && hasRequiredPermissions()) {
            startAndBindService()
        } else {
            updateStatusUi("CAMERA PERMISSION REQUIRED")
        }
    }

    private fun hasRequiredPermissions(): Boolean {
        return ContextCompat.checkSelfPermission(
            this,
            Manifest.permission.CAMERA
        ) == PackageManager.PERMISSION_GRANTED
    }

    private fun startAndBindService() {
        val intent = Intent(this, StreamForegroundService::class.java)
        ContextCompat.startForegroundService(this, intent)
        bindService(intent, connection, Context.BIND_AUTO_CREATE)
    }

    private fun applyPreviewAspect(bufferW: Int, bufferH: Int, sensorOrientation: Int) {
        textureView.surfaceTexture?.setDefaultBufferSize(bufferW, bufferH)
        // Portrait activity: 90/270-degree sensor swaps width & height on screen.
        if (sensorOrientation == 90 || sensorOrientation == 270) {
            textureView.setAspectRatio(bufferH, bufferW)
        } else {
            textureView.setAspectRatio(bufferW, bufferH)
        }
    }

    private fun updateStatusUi(status: String) {
        statusView.text = status.uppercase()
        val isLive = status.startsWith("LIVE", ignoreCase = true)
        statusDot.background = GradientDrawable().apply {
            shape = GradientDrawable.OVAL
            setColor(if (isLive) COLOR_BLUE else COLOR_RUST)
        }
    }

    private fun refreshButtons() {
        val eng = service?.engine ?: return
        val isFront = eng.lensFacing == CameraCharacteristics.LENS_FACING_FRONT
        val is1080 = eng.targetWidth >= 1920

        camBtn.text = if (isFront) "CAM: FRONT" else "CAM: REAR"
        styleMonoButton(camBtn, active = isFront)

        resBtn.text = if (is1080) "RES: 1080P" else "RES: 720P"
        styleMonoButton(resBtn, active = is1080)

        torchBtn.text = if (eng.torchEnabled) "TORCH: ON" else "TORCH: OFF"
        styleMonoButton(torchBtn, active = eng.torchEnabled)
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    private fun styleMonoButton(btn: Button, active: Boolean) {
        btn.setTextColor(if (active) COLOR_PAPER else COLOR_INK)
        btn.background = GradientDrawable().apply {
            shape = GradientDrawable.RECTANGLE
            setColor(if (active) COLOR_INK else COLOR_PAPER)
            setStroke(dp(1), COLOR_INK)
        }
    }

    private fun buildUi(): View {
        val root = FrameLayout(this).apply {
            setBackgroundColor(COLOR_FOREST_DARK)
            setPadding(dp(12), dp(12), dp(12), dp(12))
        }

        // Paper sheet card matching xivlabs.tech .paper-sheet
        val sheet = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                setColor(COLOR_PAPER)
                setStroke(dp(1), COLOR_BORDER)
            }
        }

        // Header bar (.paper-piece-bar aesthetic)
        val header = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(COLOR_PAPER_SOFT)
            setPadding(dp(14), dp(12), dp(14), dp(12))
        }

        val brandPill = TextView(this).apply {
            text = "ABRIDGE"
            typeface = Typeface.MONOSPACE
            setTypeface(typeface, Typeface.BOLD)
            textSize = 13f
            letterSpacing = 0.08f
            setTextColor(COLOR_PAPER)
            setBackgroundColor(COLOR_INK)
            setPadding(dp(10), dp(5), dp(10), dp(5))
        }
        header.addView(brandPill)

        val metaLabel = TextView(this).apply {
            text = "USB WEBCAM"
            typeface = Typeface.MONOSPACE
            textSize = 11f
            letterSpacing = 0.06f
            setTextColor(COLOR_MUTED)
            gravity = Gravity.END
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        header.addView(metaLabel)
        sheet.addView(header)
        sheet.addView(makeDivider())

        // Status strip
        val statusBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(14), dp(10), dp(14), dp(10))
        }
        statusDot = View(this).apply {
            layoutParams = LinearLayout.LayoutParams(dp(8), dp(8)).apply {
                marginEnd = dp(8)
            }
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(COLOR_RUST)
            }
        }
        statusView = TextView(this).apply {
            text = "INITIALIZING..."
            typeface = Typeface.MONOSPACE
            textSize = 11f
            letterSpacing = 0.05f
            setTextColor(COLOR_INK)
        }
        statusBar.addView(statusDot)
        statusBar.addView(statusView)
        sheet.addView(statusBar)

        // Aspect-locked camera viewport inside forest-dark frame
        val viewportContainer = FrameLayout(this).apply {
            setBackgroundColor(COLOR_FOREST_DARK)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                0,
                1f
            ).apply {
                setMargins(dp(12), 0, dp(12), dp(12))
            }
        }

        textureView = AspectRatioTextureView(this).apply {
            layoutParams = FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT,
                Gravity.CENTER
            )
            surfaceTextureListener = object : TextureView.SurfaceTextureListener {
                override fun onSurfaceTextureAvailable(st: SurfaceTexture, w: Int, h: Int) {
                    service?.engine?.let { eng ->
                        st.setDefaultBufferSize(eng.targetWidth, eng.targetHeight)
                        applyPreviewAspect(eng.targetWidth, eng.targetHeight, eng.sensorOrientation)
                    }
                    previewSurface = Surface(st)
                    service?.engine?.setPreviewSurface(previewSurface)
                }

                override fun onSurfaceTextureSizeChanged(st: SurfaceTexture, w: Int, h: Int) {}
                override fun onSurfaceTextureDestroyed(st: SurfaceTexture): Boolean {
                    service?.engine?.setPreviewSurface(null)
                    previewSurface?.release()
                    previewSurface = null
                    return true
                }

                override fun onSurfaceTextureUpdated(st: SurfaceTexture) {}
            }
        }
        viewportContainer.addView(textureView)
        sheet.addView(viewportContainer)

        // Controls
        val row1 = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(dp(10), 0, dp(10), dp(8))
        }
        camBtn = makeMonoButton("CAM: REAR") {
            service?.engine?.toggleCamera()
            refreshButtons()
        }
        resBtn = makeMonoButton("RES: 720P") {
            val eng = service?.engine ?: return@makeMonoButton
            if (eng.targetWidth >= 1920) eng.setResolution(1280, 720)
            else eng.setResolution(1920, 1080)
            refreshButtons()
        }
        row1.addView(camBtn)
        row1.addView(resBtn)
        sheet.addView(row1)

        val row2 = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(dp(10), 0, dp(10), dp(12))
        }
        torchBtn = makeMonoButton("TORCH: OFF") {
            service?.engine?.toggleTorch()
            refreshButtons()
        }
        val dimBtn = makeMonoButton("DIM SCREEN") {
            dimOverlay.visibility = View.VISIBLE
        }
        val stopBtn = makeMonoButton("EXIT") {
            stopService(Intent(this, StreamForegroundService::class.java))
            finish()
        }
        row2.addView(torchBtn)
        row2.addView(dimBtn)
        row2.addView(stopBtn)
        sheet.addView(row2)

        root.addView(sheet)

        dimOverlay = FrameLayout(this).apply {
            setBackgroundColor(Color.BLACK)
            visibility = View.GONE
            setOnClickListener { visibility = View.GONE }
            addView(
                TextView(this@MainActivity).apply {
                    text = "STREAMING ACTIVE // TAP TO WAKE"
                    typeface = Typeface.MONOSPACE
                    textSize = 11f
                    letterSpacing = 0.08f
                    setTextColor(Color.parseColor("#3F3E3B"))
                    gravity = Gravity.CENTER
                }
            )
        }
        root.addView(dimOverlay)
        return root
    }

    private fun makeDivider(): View {
        return View(this).apply {
            setBackgroundColor(COLOR_BORDER)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                dp(1)
            )
        }
    }

    private fun makeMonoButton(label: String, onClick: () -> Unit): Button {
        return Button(this).apply {
            text = label
            typeface = Typeface.MONOSPACE
            setTypeface(typeface, Typeface.BOLD)
            textSize = 11f
            letterSpacing = 0.05f
            isAllCaps = true
            minHeight = dp(42)
            minimumHeight = dp(42)
            setPadding(dp(8), dp(8), dp(8), dp(8))
            layoutParams = LinearLayout.LayoutParams(
                0,
                LinearLayout.LayoutParams.WRAP_CONTENT,
                1f
            ).apply {
                setMargins(dp(4), 0, dp(4), 0)
            }
            styleMonoButton(this, active = false)
            setOnClickListener { onClick() }
        }
    }
}
