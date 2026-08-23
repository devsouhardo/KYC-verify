package com.veritas.sdk.capture

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Shader
import android.os.Looper
import android.provider.Settings
import android.util.AttributeSet
import android.view.View

/**
 * The selfie guide drawn over the front-camera preview: a dimmed frame with an
 * oval the face sits inside, plus the turn cue for an active challenge — a
 * half-frame wash and a chevron on the side to turn toward, the same cue the
 * web journey shows (`Selfie.module.css`, variant D). States only, never a
 * score: applicants never see numbers.
 *
 * The preview is mirrored, so "turn left" points left on screen with no flip.
 */
class FaceGuideOverlay @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyle: Int = 0,
) : View(context, attrs, defStyle) {

    private val scrim = Paint().apply { color = Color.argb(140, 0, 0, 0) }
    private val border = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 6f
        color = Color.WHITE
    }
    // Lime, fading out toward the middle — the web journey's turn wash
    // (`linear-gradient(90deg, rgba(159,232,112,.45), transparent)`) to the
    // colour; the shader is rebuilt on resize, never in onDraw.
    private val wash = Paint()
    private val chevron = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 14f
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
        color = CUE
    }
    // Preallocated: both are rewritten every frame, never allocated in onDraw.
    private val cutout = Path().apply { fillType = Path.FillType.EVEN_ODD }
    private val arrow = Path()

    private var phase: LivenessCapture.Phase = LivenessCapture.Phase.HOLD_STILL
    private var prompt: String? = null
    private var pulse: ValueAnimator? = null
    private var washLeft: LinearGradient? = null
    private var washRight: LinearGradient? = null

    /** Drive straight off `LivenessCapture.start`'s phase callback. */
    fun show(phase: LivenessCapture.Phase, challenge: com.veritas.sdk.FaceResult.Challenge?) {
        this.phase = phase
        prompt = challenge?.prompt
        border.color = if (phase == LivenessCapture.Phase.TURN) CUE else Color.WHITE
        contentDescription = when {
            phase == LivenessCapture.Phase.TURN && prompt != null -> promptMessage(prompt!!)
            phase == LivenessCapture.Phase.CHECKING -> "Checking"
            else -> "Keep your face inside the oval"
        }
        animatePulse(phase == LivenessCapture.Phase.HOLD_STILL)
        invalidate()
    }

    /** The oval in view coordinates — the framing hint the capture screen uses. */
    fun guide(): RectF {
        val w = width * 0.62f
        val h = w * 1.35f
        val left = (width - w) / 2f
        val top = (height - h) / 2f
        return RectF(left, top, left + w, top + h)
    }

    override fun onDraw(canvas: Canvas) {
        val oval = guide()
        cutout.reset()
        cutout.addRect(0f, 0f, width.toFloat(), height.toFloat(), Path.Direction.CW)
        cutout.addOval(oval, Path.Direction.CW)
        // EVEN_ODD rather than clipOutPath: that one is API 26, this SDK is 24.
        canvas.drawPath(cutout, scrim)
        canvas.drawOval(oval, border)

        val turn = prompt.takeIf { phase == LivenessCapture.Phase.TURN } ?: return
        val left = turn == "turn_left"
        wash.shader = if (left) washLeft else washRight
        canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), wash)
        // Chevron pointing the way to turn, on that half of the frame.
        val x = if (left) width * 0.12f else width * 0.88f
        val tip = if (left) -1f else 1f
        val arm = height * 0.045f
        val y = height / 2f
        arrow.reset()
        arrow.moveTo(x - tip * arm * 0.7f, y - arm)
        arrow.lineTo(x + tip * arm * 0.7f, y)
        arrow.lineTo(x - tip * arm * 0.7f, y + arm)
        canvas.drawPath(arrow, chevron)
    }

    /**
     * "Recording" breathes so the applicant knows to stay put. Off when the
     * system's animator scale is 0 — Android's reduced-motion setting — where
     * the colour state alone carries it.
     */
    private fun animatePulse(on: Boolean) {
        pulse?.cancel()
        pulse = null
        border.alpha = 255
        // No Looper = not the UI thread (a host driving the view straight off a
        // worker, or a render in a test): the state colour carries it instead of
        // ValueAnimator throwing.
        if (!on || Looper.myLooper() == null) return
        if (Settings.Global.getFloat(context.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f) return
        pulse = ValueAnimator.ofInt(120, 255).apply {
            duration = 900
            repeatMode = ValueAnimator.REVERSE
            repeatCount = ValueAnimator.INFINITE
            addUpdateListener {
                border.alpha = it.animatedValue as Int
                invalidate()
            }
            start()
        }
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        val reach = w * 0.55f
        washLeft = LinearGradient(0f, 0f, reach, 0f, WASH, Color.TRANSPARENT, Shader.TileMode.CLAMP)
        washRight = LinearGradient(w.toFloat(), 0f, w - reach, 0f, WASH, Color.TRANSPARENT, Shader.TileMode.CLAMP)
    }

    override fun onDetachedFromWindow() {
        pulse?.cancel()
        super.onDetachedFromWindow()
    }

    private companion object {
        /** The web journey's turn cue lime, same value on both platforms. */
        val CUE = Color.parseColor("#9FE870")
        val WASH = Color.argb(115, 159, 232, 112)
    }
}
