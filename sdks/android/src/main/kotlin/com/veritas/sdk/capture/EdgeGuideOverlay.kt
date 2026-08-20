package com.veritas.sdk.capture

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.util.AttributeSet
import android.view.View

/**
 * The document edge guide drawn over the preview: a dimmed frame with an
 * ID-1 (85.6 x 54 mm) cutout the applicant lines the card up inside. The
 * border turns from neutral to "ready" once [quality] says the frame passes
 * the gate — a state, never a score (applicants never see numbers).
 */
class EdgeGuideOverlay @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyle: Int = 0,
) : View(context, attrs, defStyle) {

    /** ID-1 card, the shape of every document the levels accept. */
    private val aspect = 85.6f / 54f

    private val scrim = Paint().apply { color = Color.argb(140, 0, 0, 0) }
    private val border = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 6f
        color = Color.WHITE
    }

    var quality: Quality? = null
        set(value) {
            field = value
            border.color = if (value?.ok == true) Color.parseColor("#3DDC84") else Color.WHITE
            contentDescription = if (value?.ok == true) "Document framed and ready" else "Line the document up inside the frame"
            invalidate()
        }

    /** The cutout in view coordinates — the crop hint the capture screen uses. */
    fun guide(): RectF {
        val margin = width * 0.06f
        val w = width - 2 * margin
        val h = w / aspect
        val top = (height - h) / 2f
        return RectF(margin, top, margin + w, top + h)
    }

    override fun onDraw(canvas: Canvas) {
        val rect = guide()
        val radius = rect.height() * 0.06f
        // Everything outside the card window dims, so the frame reads at a
        // glance. Four bands rather than a clipped path: clipOutPath is API 26
        // and this SDK still supports 24.
        val w = width.toFloat()
        val h = height.toFloat()
        canvas.drawRect(0f, 0f, w, rect.top, scrim)
        canvas.drawRect(0f, rect.bottom, w, h, scrim)
        canvas.drawRect(0f, rect.top, rect.left, rect.bottom, scrim)
        canvas.drawRect(rect.right, rect.top, w, rect.bottom, scrim)
        canvas.drawRoundRect(rect, radius, radius, border)
    }
}
