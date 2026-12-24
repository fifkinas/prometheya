package ua.net.svarog.kiosk

import android.app.Activity
import android.graphics.Color
import android.graphics.Typeface
import android.net.ConnectivityManager
import android.net.Network
import android.net.wifi.WifiConfiguration
import android.net.wifi.WifiManager
import android.os.Build
import android.os.SystemClock
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.util.Log
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView
import java.time.Instant
import java.time.format.DateTimeFormatter
import java.util.concurrent.Executors
import ua.net.svarog.kiosk.core.KYIV
import ua.net.svarog.kiosk.core.PinAttempt
import ua.net.svarog.kiosk.core.PinDoor
import ua.net.svarog.kiosk.core.WifiCard

/**
 * The native card a failed load draws (P-144 D7):
 * «Немає зв'язку із сервером» over «Пробую ще раз о HH:MM:SS».
 * Seven taps on its version line open the service PIN -- the offline door, for
 * the day a changed Wi-Fi passphrase leaves the server unreachable. That day the
 * page still loads, from the site's own cache, and no load fails: so seven taps in
 * the top left corner ([ua.net.svarog.kiosk.core.CornerTaps]) open the same PIN over
 * any page, without the two lines that speak of a lost server. Since
 * P-154 D1.1 the right PIN opens the shell's own Wi-Fi card, never Android's
 * Settings: two fields that join a network, inside the lock task. Five wrong
 * PINs close the door for five minutes, doubling.
 *
 * Neither box stays open by itself: a minute without a touch closes the PIN's, two
 * the Wi-Fi card, and a dark screen both, with what was typed thrown away. Typing on
 * the touch keyboard is a touch, a scan is none. A scan made meanwhile lands in the
 * box and is lost, so the page must get its focus back.
 */
class OfflineCard(
    private val activity: Activity,
    private val onRetry: () -> Unit,
    private val onLeft: () -> Unit,
) {
    val view: LinearLayout
    private val title: TextView
    private val retryLine: TextView
    private val versionLine: TextView
    private val pinBox: LinearLayout
    private val pinField: EditText
    private val pinMessage: TextView
    private val wifiBox: LinearLayout
    private val ssidField: EditText
    private val passwordField: EditText
    private val showPassword: CheckBox
    private val hiddenNetwork: CheckBox
    private val connectButton: Button
    private val wifiLine: TextView
    private val hashing = Executors.newSingleThreadExecutor()

    private var taps = 0
    private var lastTapMs = 0L

    /** Opened by the corner over a page that did load: closing the boxes gives the page back. */
    private var overPage = false

    /** Which opening of the PIN box this is: an answer computed for an earlier one opens nothing. */
    private var pinOpening = 0
    private var wifiState: WifiCard.State = WifiCard.State.Form
    private var networkWatch: ConnectivityManager.NetworkCallback? = null
    private val wifiTick = Runnable { tickWifi() }
    private val idle = Runnable { closeBoxes() }
    private var lastFingerMs = 0L

    /** The key going through now is a scanner's, not a hand's on the touch keyboard ([KioskActivity.dispatchKeyEvent]). */
    var scanning = false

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
        title = TextView(activity).apply {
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
        pinMessage = message(px(8))
        pinBox = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            visibility = View.GONE
            addView(label(R.string.pin_title, 20f))
            addView(pinField)
            addView(pinMessage)
            addView(row(button(R.string.pin_open) { tryPin() }, button(R.string.pin_cancel) { closePin(); leavePage() }))
        }

        // The Wi-Fi card (P-154 D1.1): the plan's words, WPA2-PSK, nothing else of the tablet.
        ssidField = field(InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS, px(320))
        passwordField = field(InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD, px(320))
        showPassword = CheckBox(activity).apply {
            text = activity.getString(R.string.wifi_show)
            setTextColor(Color.WHITE)
            setOnCheckedChangeListener { _, shown ->
                passwordField.inputType = InputType.TYPE_CLASS_TEXT or
                    if (shown) InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD else InputType.TYPE_TEXT_VARIATION_PASSWORD
                passwordField.setSelection(passwordField.text.length)
            }
        }
        hiddenNetwork = CheckBox(activity).apply {
            text = activity.getString(R.string.wifi_hidden)
            setTextColor(Color.WHITE)
        }
        connectButton = button(R.string.wifi_connect) { connectWifi() }
        wifiLine = message(px(8))
        wifiBox = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            visibility = View.GONE
            addView(label(R.string.wifi_title, 22f))
            addView(label(R.string.wifi_ssid, 16f))
            addView(ssidField)
            addView(label(R.string.wifi_password, 16f))
            addView(passwordField)
            addView(row(showPassword, hiddenNetwork))
            addView(wifiLine)
            addView(row(connectButton, button(R.string.wifi_close) { closeWifi(); leavePage() }))
        }
        val watcher = object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = Unit
            override fun afterTextChanged(s: Editable?) {
                refreshConnect()
                if (!scanning) waitOn()
            }
        }
        pinField.addTextChangedListener(watcher)
        ssidField.addTextChangedListener(watcher)
        passwordField.addTextChangedListener(watcher)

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
        view.addView(wifiBox, LinearLayout.LayoutParams(wrap, wrap))
        view.addView(versionLine, LinearLayout.LayoutParams(wrap, wrap))
        refreshConnect()
    }

    private fun label(text: Int, size: Float) = TextView(activity).apply {
        this.text = activity.getString(text)
        setTextColor(Color.WHITE)
        textSize = size
        gravity = Gravity.CENTER
    }

    private fun message(pad: Int) = TextView(activity).apply {
        setTextColor(Color.rgb(0xff, 0xd6, 0x0a))
        textSize = 18f
        gravity = Gravity.CENTER
        setPadding(0, pad, 0, pad)
    }

    private fun field(type: Int, width: Int) = EditText(activity).apply {
        inputType = type
        setTextColor(Color.WHITE)
        textSize = 22f
        gravity = Gravity.CENTER
        minWidth = width
        isSingleLine = true
    }

    private fun button(text: Int, onClick: () -> Unit) = Button(activity).apply {
        this.text = activity.getString(text)
        setOnClickListener { onClick() }
    }

    private fun row(vararg views: View) = LinearLayout(activity).apply {
        orientation = LinearLayout.HORIZONTAL
        gravity = Gravity.CENTER
        views.forEach { addView(it) }
    }

    fun show(retryAtMs: Long) {
        retryLine.text = activity.getString(R.string.offline_retry_at, clock(retryAtMs, seconds = true))
        draw(overPage = false)
    }

    fun showRetrying() {
        if (visible) retryLine.text = activity.getString(R.string.offline_retrying)
    }

    private fun draw(overPage: Boolean) {
        this.overPage = overPage
        val lines = if (overPage) View.GONE else View.VISIBLE
        title.visibility = lines
        retryLine.visibility = lines
        view.visibility = View.VISIBLE
    }

    /** The page is back: every box closes, the fields are emptied. */
    fun hide() {
        hideKeyboard()
        view.visibility = View.GONE
        overPage = false
        closePin()
        closeWifi()
    }

    private fun tap() {
        val now = System.currentTimeMillis()
        taps = if (now - lastTapMs < 1_500) taps + 1 else 1
        lastTapMs = now
        if (taps >= 7) {
            taps = 0
            openPin()
        }
    }

    /** The service PIN, on the card or, by the corner, over the page. The PIN's own rules are the same. */
    fun openPin() {
        if (wifiBox.visibility == View.VISIBLE) return
        if (!visible) draw(overPage = true)
        pinOpening++
        pinBox.visibility = View.VISIBLE
        pinMessage.text = ""
        pinField.setText("")
        pinField.requestFocus()
        touched()
    }

    /** A finger is here: the open box has its whole time again. */
    fun touched() {
        lastFingerMs = SystemClock.uptimeMillis()
        waitOn()
    }

    private fun waitOn() {
        Kiosk.main.removeCallbacks(idle)
        val time = when {
            pinBox.visibility == View.VISIBLE -> PinDoor.IDLE_MS
            wifiBox.visibility == View.VISIBLE -> WifiCard.IDLE_MS
            else -> return
        }
        Kiosk.main.postDelayed(idle, PinDoor.boxTimeMs(time, SystemClock.uptimeMillis() - lastFingerMs))
    }

    /** Nobody is here, or the screen went dark: as «Скасувати» and «Закрити». */
    fun closeBoxes() {
        Kiosk.main.removeCallbacks(idle)
        closePin()
        closeWifi()
        leavePage()
    }

    /** A box closed by hand over a page that did load uncovers it; over a failed load the card stays. */
    private fun leavePage() {
        if (!overPage) return hideKeyboard()
        hide()
        onLeft()
    }

    /** The typed-in field goes; its keyboard would stay, over the page or over the card's own lines. */
    private fun hideKeyboard() {
        activity.getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(view.windowToken, 0)
    }

    private fun closePin() {
        pinOpening++
        pinBox.visibility = View.GONE
        pinField.setText("")
        pinMessage.text = ""
    }

    private fun tryPin() {
        val pin = pinField.text.toString()
        pinField.setText("")
        val store = Kiosk.store
        val opening = pinOpening
        // PBKDF2 takes a moment on a tablet: off the main thread, the answer posted back.
        // One attempt at a time, the count read and written inside it, so two quick
        // presses are two tries, never one.
        hashing.execute {
            val (result, next) = PinDoor.attempt(pin, store.pinRecord(), store.pinState, System.currentTimeMillis())
            store.pinState = next
            Kiosk.main.post {
                // «Скасувати» or a loaded page closed the box meanwhile: the try counts, the door stays shut.
                if (opening != pinOpening) return@post
                when (result) {
                    is PinAttempt.Open -> {
                        closePin()
                        openWifi()
                    }
                    is PinAttempt.Wrong -> pinMessage.text = activity.getString(R.string.pin_wrong, result.triesLeft)
                    is PinAttempt.Locked ->
                        pinMessage.text = activity.getString(R.string.pin_locked, clock(result.untilMs, seconds = false))
                    // A second press while the first was being checked: its «Невірний PIN» stays.
                    is PinAttempt.Empty -> if (pinMessage.text.isEmpty()) pinMessage.text = activity.getString(R.string.pin_empty)
                    is PinAttempt.NoPin -> pinMessage.text = activity.getString(R.string.pin_none)
                }
            }
        }
    }

    // -- the Wi-Fi card (P-154 D1.1) -------------------------------------------

    private fun openWifi() {
        wifiState = WifiCard.State.Form
        ssidField.setText("")
        passwordField.setText("")
        showPassword.isChecked = false
        hiddenNetwork.isChecked = false
        wifiLine.text = ""
        wifiBox.visibility = View.VISIBLE
        ssidField.requestFocus()
        refreshConnect()
        touched()
    }

    private fun closeWifi() {
        stopWatching()
        Kiosk.main.removeCallbacks(wifiTick)
        wifiState = WifiCard.State.Form
        wifiBox.visibility = View.GONE
        ssidField.setText("")
        passwordField.setText("")
        wifiLine.text = ""
    }

    private fun refreshConnect() {
        connectButton.isEnabled = WifiCard.connectEnabled(
            wifiState, ssidField.text.toString(), passwordField.text.toString(),
        )
    }

    private fun connectWifi() {
        val ssid = ssidField.text.toString()
        val password = passwordField.text.toString()
        val connecting = WifiCard.connect(wifiState, ssid, password, System.currentTimeMillis()) ?: return
        render(connecting)
        val refusal = joinNetwork(ssid, password, hiddenNetwork.isChecked)
        render(WifiCard.added(wifiState, refusal))
        if (wifiState is WifiCard.State.Connecting) {
            watchForNetwork()
            Kiosk.main.postDelayed(wifiTick, WifiCard.CONNECT_TIMEOUT_MS)
        }
    }

    private fun tickWifi() {
        render(WifiCard.tick(wifiState, System.currentTimeMillis()))
        if (wifiState is WifiCard.State.Connecting) Kiosk.main.postDelayed(wifiTick, 1_000) else stopWatching()
    }

    private fun render(state: WifiCard.State) {
        wifiState = state
        wifiLine.text = when (state) {
            is WifiCard.State.Form -> ""
            is WifiCard.State.Connecting -> activity.getString(R.string.wifi_connecting, state.ssid)
            is WifiCard.State.TimedOut -> activity.getString(R.string.wifi_timed_out, state.ssid)
            is WifiCard.State.Rejected -> activity.getString(R.string.wifi_rejected, state.code)
        }
        refreshConnect()
    }

    /**
     * WPA2-PSK, added and enabled: `addNetworkPrivileged` from Android 12, `addNetwork`
     * below it, then `enableNetwork`. Both are deprecated for ordinary apps and kept
     * for a Device Owner. No known network is ever removed. Null when Android took it.
     */
    @Suppress("DEPRECATION")
    private fun joinNetwork(ssid: String, password: String, hidden: Boolean): Int? {
        val wifi = activity.applicationContext.getSystemService(WifiManager::class.java)
        return try {
            if (!wifi.isWifiEnabled) wifi.isWifiEnabled = true
            val config = WifiConfiguration().apply {
                SSID = WifiCard.ssidLiteral(ssid)
                preSharedKey = WifiCard.pskLiteral(password)
                hiddenSSID = hidden
                allowedKeyManagement.set(WifiConfiguration.KeyMgmt.WPA_PSK)
            }
            val networkId = if (Build.VERSION.SDK_INT >= 31) {
                val result = wifi.addNetworkPrivileged(config)
                if (result.statusCode != WifiManager.AddNetworkResult.STATUS_SUCCESS) return result.statusCode
                result.networkId
            } else {
                wifi.addNetwork(config).also { if (it < 0) return WifiCard.ADD_REFUSED }
            }
            if (!wifi.enableNetwork(networkId, true) && Build.VERSION.SDK_INT < 31) {
                // From Android 12 the added network joins by itself; below it, an enable refused is final.
                return WifiCard.ENABLE_REFUSED
            }
            null
        } catch (e: Exception) {
            Log.w("PrometheyaKiosk", "wifi card: the network was not added", e)
            WifiCard.ADD_REFUSED
        }
    }

    /** A new default network: the card's own retry loads the page, and the page closes the card. */
    private fun watchForNetwork() {
        stopWatching()
        val cm = activity.applicationContext.getSystemService(ConnectivityManager::class.java)
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                Kiosk.main.post { if (wifiState is WifiCard.State.Connecting) onRetry() }
            }
        }
        try {
            cm.registerDefaultNetworkCallback(callback)
            networkWatch = callback
        } catch (e: Exception) {
            Log.w("PrometheyaKiosk", "wifi card: no network callback", e)
        }
    }

    private fun stopWatching() {
        val callback = networkWatch ?: return
        networkWatch = null
        try {
            activity.applicationContext.getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(callback)
        } catch (e: Exception) {
            // Already gone: nothing to undo.
        }
    }

    private fun clock(ms: Long, seconds: Boolean): String =
        DateTimeFormatter.ofPattern(if (seconds) "HH:mm:ss" else "HH:mm").format(Instant.ofEpochMilli(ms).atZone(KYIV))
}
