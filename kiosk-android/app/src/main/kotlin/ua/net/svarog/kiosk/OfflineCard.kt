package ua.net.svarog.kiosk

import android.app.Activity
import android.graphics.Color
import android.graphics.Typeface
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import java.time.Instant
import java.time.format.DateTimeFormatter
import java.util.concurrent.Executors
import ua.net.svarog.kiosk.core.KYIV
import ua.net.svarog.kiosk.core.PinAttempt
import ua.net.svarog.kiosk.core.PinDoor

/**
 * The native card a failed load draws (P-144 D7):
 * «Немає зв'язку із сервером» over «Пробую ще раз о HH:MM:SS».
 * Seven taps on its version line open the service PIN -- the offline door of
 * D9, for the day a changed Wi-Fi passphrase leaves the server unreachable: the
 * right PIN opens the Wi-Fi panel for ten minutes, inside the lock task; five
 * wrong ones close the door for five minutes, doubling.
 */
class OfflineCard(private val activity: Activity, private val onRetry: () -> Unit) {
    val view: LinearLayout
    private val retryLine: TextView
    private val versionLine: TextView
    private val pinBox: LinearLayout
    private val pinField: EditText
    private val pinMessage: TextView
    private val hashing = Executors.newSingleThreadExecutor()

    private var taps = 0
    private var lastTapMs = 0L

    val visible: Boolean get() = view.visibility == View.VISIBLE

    init {
        val dp = activity.resources.displayMetrics.density
        fun px(v: Int) = (v * dp).toInt()

        view = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.rgb(0x1c, 0x1c, 0x1e))
            setPadding(px(32), px(32), px(32), px(32))
            isClickable = true
        }
        val title = TextView(activity).apply {
            text = activity.getString(R.string.offline_title)
            setTextColor(Color.WHITE)
            textSize = 30f
            typeface = Typeface.DEFAULT_BOLD
            gravity = Gravity.CENTER
        }
        retryLine = TextView(activity).apply {
            setTextColor(Color.rgb(0xd1, 0xd1, 0xd6))
            textSize = 22f
            gravity = Gravity.CENTER
            setPadding(0, px(12), 0, px(24))
            setOnClickListener { onRetry() }
        }
        pinField = EditText(activity).apply {
            hint = activity.getString(R.string.pin_hint)
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_VARIATION_PASSWORD
            setTextColor(Color.WHITE)
            setHintTextColor(Color.GRAY)
            textSize = 24f
            gravity = Gravity.CENTER
            minWidth = px(220)
        }
        pinMessage = TextView(activity).apply {
            setTextColor(Color.rgb(0xff, 0xd6, 0x0a))
            textSize = 18f
            gravity = Gravity.CENTER
            setPadding(0, px(8), 0, px(8))
        }
        val open = Button(activity).apply {
            text = activity.getString(R.string.pin_open)
            setOnClickListener { tryPin() }
        }
        val cancel = Button(activity).apply {
            text = activity.getString(R.string.pin_cancel)
            setOnClickListener { closePin() }
        }
        pinBox = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            visibility = View.GONE
            addView(TextView(activity).apply {
                text = activity.getString(R.string.pin_title)
                setTextColor(Color.WHITE)
                textSize = 20f
                gravity = Gravity.CENTER
            })
            addView(pinField)
            addView(pinMessage)
            addView(LinearLayout(activity).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER
                addView(open)
                addView(cancel)
            })
        }
        versionLine = TextView(activity).apply {
            text = activity.getString(R.string.offline_version, BuildConfig.VERSION_NAME)
            setTextColor(Color.GRAY)
            textSize = 14f
            gravity = Gravity.CENTER
            setPadding(px(24), px(32), px(24), px(16))
            setOnClickListener { tap() }
        }
        val wrap = ViewGroup.LayoutParams.WRAP_CONTENT
        view.addView(title, LinearLayout.LayoutParams(wrap, wrap))
        view.addView(retryLine, LinearLayout.LayoutParams(wrap, wrap))
        view.addView(pinBox, LinearLayout.LayoutParams(wrap, wrap))
        view.addView(versionLine, LinearLayout.LayoutParams(wrap, wrap))
    }

    fun show(retryAtMs: Long) {
        retryLine.text = activity.getString(R.string.offline_retry_at, clock(retryAtMs, seconds = true))
        view.visibility = View.VISIBLE
    }

    fun showRetrying() {
        if (visible) retryLine.text = activity.getString(R.string.offline_retrying)
    }

    fun hide() {
        view.visibility = View.GONE
        closePin()
    }

    private fun tap() {
        val now = System.currentTimeMillis()
        taps = if (now - lastTapMs < 1_500) taps + 1 else 1
        lastTapMs = now
        if (taps >= 7) {
            taps = 0
            pinBox.visibility = View.VISIBLE
            pinMessage.text = ""
            pinField.setText("")
            pinField.requestFocus()
        }
    }

    private fun closePin() {
        pinBox.visibility = View.GONE
        pinField.setText("")
        pinMessage.text = ""
    }

    private fun tryPin() {
        val pin = pinField.text.toString()
        pinField.setText("")
        val store = Kiosk.store
        // PBKDF2 takes a moment on a tablet: off the main thread, the answer posted back.
        // One attempt at a time, the count read and written inside it, so two quick
        // presses are two tries, never one.
        hashing.execute {
            val (result, next) = PinDoor.attempt(pin, store.pinRecord(), store.pinState, System.currentTimeMillis())
            store.pinState = next
            Kiosk.main.post {
                when (result) {
                    is PinAttempt.Open -> {
                        closePin()
                        Doors.openWifi(activity)
                    }
                    is PinAttempt.Wrong -> pinMessage.text = activity.getString(R.string.pin_wrong, result.triesLeft)
                    is PinAttempt.Locked ->
                        pinMessage.text = activity.getString(R.string.pin_locked, clock(result.untilMs, seconds = false))
                    is PinAttempt.NoPin -> pinMessage.text = activity.getString(R.string.pin_none)
                }
            }
        }
    }

    private fun clock(ms: Long, seconds: Boolean): String =
        DateTimeFormatter.ofPattern(if (seconds) "HH:mm:ss" else "HH:mm").format(Instant.ofEpochMilli(ms).atZone(KYIV))
}
