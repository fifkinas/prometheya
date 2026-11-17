package ua.net.svarog.kiosk

import android.annotation.SuppressLint
import android.app.Activity
import android.graphics.Color
import android.graphics.Typeface
import android.os.SystemClock
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import ua.net.svarog.kiosk.core.Hold
import ua.net.svarog.kiosk.core.OrdersClient
import ua.net.svarog.kiosk.core.RetireCard

/**
 * P-154 D2.3 -- the native card a `retire_kiosk` order draws over the page. A
 * page cannot draw it, press it or answer it: the order came by the shell's own
 * request, and only a hand held on the button for three seconds retires the
 * tablet. «Не знімати» answers `declined`; ten minutes untouched answer `expired`.
 */
class RetireCardView(private val activity: Activity) {
    val view: LinearLayout
    private val holdButton: Button
    private val hold = Hold()
    private var card: RetireCard? = null

    private val holdCheck = object : Runnable {
        override fun run() {
            val shown = card ?: return
            val now = SystemClock.elapsedRealtime()
            if (shown.expired(now)) {
                decide(shown, OrdersClient.ACK_EXPIRED)
            } else if (hold.complete(now)) {
                decide(shown, OrdersClient.ACK_DONE)
            } else {
                Kiosk.main.postDelayed(this, TICK_MS)
            }
        }
    }

    init {
        val dp = activity.resources.displayMetrics.density
        fun px(v: Int) = (v * dp).toInt()
        view = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.rgb(0x1c, 0x1c, 0x1e))
            setPadding(px(48), px(48), px(48), px(48))
            isClickable = true
            visibility = View.GONE
        }
        val title = TextView(activity).apply {
            text = activity.getString(R.string.retire_title)
            setTextColor(Color.WHITE)
            textSize = 30f
            typeface = Typeface.DEFAULT_BOLD
            gravity = Gravity.CENTER
        }
        val body = TextView(activity).apply {
            text = activity.getString(R.string.retire_body)
            setTextColor(Color.rgb(0xd1, 0xd1, 0xd6))
            textSize = 20f
            gravity = Gravity.CENTER
            setPadding(0, px(16), 0, px(32))
        }
        holdButton = Button(activity).apply {
            text = activity.getString(R.string.retire_hold)
            textSize = 20f
            setPadding(px(24), px(24), px(24), px(24))
        }
        attachHold(holdButton)
        val keep = Button(activity).apply {
            text = activity.getString(R.string.retire_keep)
            textSize = 20f
            setOnClickListener { card?.let { decide(it, OrdersClient.ACK_DECLINED) } }
        }
        val wrap = ViewGroup.LayoutParams.WRAP_CONTENT
        view.addView(title, LinearLayout.LayoutParams(wrap, wrap))
        view.addView(body, LinearLayout.LayoutParams(wrap, wrap))
        view.addView(holdButton, LinearLayout.LayoutParams(wrap, wrap))
        view.addView(keep, LinearLayout.LayoutParams(wrap, wrap).apply { topMargin = px(24) })
    }

    /** A press starts the three seconds, a release before them cancels; a tap does nothing. */
    @SuppressLint("ClickableViewAccessibility")
    private fun attachHold(button: Button) {
        button.setOnTouchListener { v, event ->
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    hold.press(SystemClock.elapsedRealtime())
                    v.isPressed = true
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    hold.release()
                    v.isPressed = false
                }
            }
            true
        }
    }

    fun show(shown: RetireCard) {
        if (card != shown) hold.release()
        card = shown
        view.visibility = View.VISIBLE
        view.bringToFront()
        Kiosk.main.removeCallbacks(holdCheck)
        Kiosk.main.post(holdCheck)
    }

    fun hide() {
        Kiosk.main.removeCallbacks(holdCheck)
        hold.release()
        card = null
        view.visibility = View.GONE
    }

    private fun decide(shown: RetireCard, status: String) {
        hide()
        Orders.retireDecided(activity, shown, status)
    }

    private companion object {
        const val TICK_MS = 100L
    }
}
