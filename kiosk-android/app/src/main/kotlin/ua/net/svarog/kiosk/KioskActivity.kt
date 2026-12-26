package ua.net.svarog.kiosk

import android.annotation.SuppressLint
import android.app.Activity
import android.app.ActivityManager
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.graphics.Bitmap
import android.net.Uri
import android.net.http.SslError
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.util.Log
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.webkit.CookieManager
import android.webkit.GeolocationPermissions
import android.webkit.PermissionRequest
import android.webkit.RenderProcessGoneDetail
import android.webkit.SslErrorHandler
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import androidx.webkit.JavaScriptReplyProxy
import androidx.webkit.WebMessageCompat
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import java.io.ByteArrayInputStream
import ua.net.svarog.kiosk.core.CornerTaps
import ua.net.svarog.kiosk.core.HomeDoor
import ua.net.svarog.kiosk.core.Messages
import ua.net.svarog.kiosk.core.OrdersClient
import ua.net.svarog.kiosk.core.ScreenClock

/**
 * The one activity: the station page full screen (P-144 D3), the bridge bound to
 * our origin by the WebView itself (D4), the native «Немає зв'язку» card and the
 * recovery rules (D7), and the focus rule of P-150 D1 -- a key that finds the
 * page unfocused is the other road to «the scanner beeps and the screen is silent».
 *
 * P-154 D2.4: the gate is on the load. A main-frame document may load only at
 * `/station` or below ([ua.net.svarog.kiosk.core.Origin.mayLoad]), asked for every
 * main-frame request of any method, in `shouldOverrideUrlLoading` and in
 * `onPageStarted`; a refusal gets an empty 403 and the page goes back to `/station`.
 */
class KioskActivity : Activity() {
    private lateinit var root: FrameLayout
    private lateinit var card: OfflineCard
    private lateinit var corner: CornerTaps
    private lateinit var retireView: RetireCardView
    private var web: WebView? = null
    private lateinit var bridge: Bridge

    /** The page's reply channel, renewed by every message it sends (its `hello` on each load). */
    private var proxy: JavaScriptReplyProxy? = null

    private var loadFailed = false
    private var failedUrl: String? = null
    private var failures = 0
    private var pageLoaded = false

    /** A fresh activity, whose own start may be a press of Home still to be passed on. */
    private var homeWaits = false

    private val screenTurned = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action == Intent.ACTION_SCREEN_OFF) {
                card.closeBoxes()
                return
            }
            // The shell's own wake echoes here too; that is no person, and the
            // plan decides again -- a start in the dark goes dark («Т-14e»).
            if (ScreenClock.isOwnWake(Kiosk.ownWakeAtMs, SystemClock.elapsedRealtime())) {
                ScreenController.evaluate(context)
                return
            }
            // Somebody woke the tablet (a key, the button): that is the person at the table.
            Kiosk.noteActivity()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Kiosk.init(this)
        Kiosk.activity = this
        bridge = Bridge(this)
        setShowWhenLocked(true)
        // This lights the screen when the activity starts (a boot, an update): the shell's own wake.
        Kiosk.ownWakeAtMs = SystemClock.elapsedRealtime()
        setTurnScreenOn(true)
        root = FrameLayout(this)
        card = OfflineCard(this, onRetry = { retryNow() }, onLeft = { focusPage() })
        corner = CornerTaps(CornerTaps.CORNER_DP * resources.displayMetrics.density)
        setContentView(root)
        buildWebView()
        root.addView(card.view, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        card.hide()
        retireView = RetireCardView(this)
        root.addView(retireView.view, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        val turns = IntentFilter(Intent.ACTION_SCREEN_ON).apply { addAction(Intent.ACTION_SCREEN_OFF) }
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(screenTurned, turns, RECEIVER_NOT_EXPORTED)
        } else {
            registerReceiver(screenTurned, turns)
        }
        Policies.apply(this)
        AccessPoint.start(this)
        if (Policies.isOwner(this)) KeepAliveService.start(this)
        Kiosk.store.shellOffer()?.let { Updater.consider(this, it) }
        loadStart()
        ScreenController.evaluate(this)
        Kiosk.main.postDelayed(watchdog, WATCHDOG_MS)
        // P-154 D2.2: the shell asks for its own orders at start and every five minutes while lit.
        Orders.ask(this, "start")
        Orders.startLitAsks(this)
        homeWaits = true
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        if (intent.action == Doors.ACTION_RELOCK) enterLockTask()
        passHomeOn(intent)
    }

    /**
     * «Т-14f»: the shell stays the persistent HOME in door 1's window, on every Android, so
     * a reboot inside it starts the shell and nothing else. There the shell itself hands the
     * Home button on to the launcher; so it does after «Зняти кіоск» on Android 14, where
     * Home can still lead here (`OwnerCalls.preferHome` says why).
     */
    private fun passHomeOn(intent: Intent?) {
        if (intent?.hasCategory(Intent.CATEGORY_HOME) != true) return
        if (!Kiosk.unlocked && Policies.isOwner(this)) return
        val launcher = HomeDoor.launcher(OwnerCalls(this).homeApps(), packageName) ?: return
        Policies.step("Home passed on to ${launcher.pkg}") {
            startActivity(
                Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)
                    .setComponent(ComponentName(launcher.pkg, launcher.activity))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            )
        }
    }

    override fun onResume() {
        super.onResume()
        Kiosk.activity = this
        AccessPoint.inFront = true
        dressSystemBars()
        if (Kiosk.unlocked) stayOutOfLockTask() else enterLockTask()
        if (homeWaits) {
            homeWaits = false
            // Android locks a fresh start by itself ([stayOutOfLockTask] has just asked for the way
            // out, a second from now, before this), and no launcher opens over a lock task.
            Kiosk.main.postDelayed({ if (!isDestroyed) passHomeOn(intent) }, FRESH_START_MS)
        }
        showRetireCard()
        focusPage()
    }

    /** P-154 D2.3: draws the waiting «Зняти кіоск» card, or acks `expired` for one past its ten minutes. */
    fun showRetireCard() {
        val pending = Kiosk.retireCard
        if (pending == null) {
            retireView.hide()
            return
        }
        if (pending.expired(SystemClock.elapsedRealtime())) {
            retireView.hide()
            Orders.retireDecided(this, pending, OrdersClient.ACK_EXPIRED)
            return
        }
        retireView.show(pending)
    }

    override fun onPause() {
        super.onPause()
        AccessPoint.inFront = false
        CookieManager.getInstance().flush()
    }

    override fun onDestroy() {
        Kiosk.main.removeCallbacks(watchdog)
        try {
            unregisterReceiver(screenTurned)
        } catch (e: IllegalArgumentException) {
            // Never registered: nothing to undo.
        }
        if (Kiosk.activity === this) Kiosk.activity = null
        card.closeBoxes()
        web?.destroy()
        super.onDestroy()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) {
            dressSystemBars()
            focusPage()
        }
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        Kiosk.noteActivity()
        if (event.action == KeyEvent.ACTION_DOWN) focusPage()
        // A scanner is a keyboard. Its Enter over the card would move on to a button, and the next
        // one press it: five scans were five wrong PINs. There only a finger presses anything.
        val scanner = event.flags and KeyEvent.FLAG_SOFT_KEYBOARD == 0
        val enter = event.keyCode == KeyEvent.KEYCODE_ENTER || event.keyCode == KeyEvent.KEYCODE_NUMPAD_ENTER
        if (card.visible && scanner && enter) return true
        card.scanning = scanner
        return super.dispatchKeyEvent(event).also { card.scanning = false }
    }

    override fun dispatchTouchEvent(ev: MotionEvent): Boolean {
        if (ev.actionMasked == MotionEvent.ACTION_DOWN) {
            Kiosk.noteActivity()
            // Seen here, before the page, so no page can stand between a person and the PIN.
            if (corner.tap(ev.x, ev.y, ev.eventTime)) {
                card.openPin()
                return true
            }
            card.touched()
        }
        return super.dispatchTouchEvent(ev)
    }

    @Deprecated("The page owns its own history; the system back key never leaves it.")
    override fun onBackPressed() {
        val view = web ?: return
        if (view.canGoBack()) view.goBack()
    }

    // -- the page --------------------------------------------------------------

    fun loadStart() {
        failures = 0
        web?.loadUrl(Kiosk.startUrl)
    }

    private fun retryNow() {
        val target = failedUrl?.takeIf { Kiosk.origin.mayLoad(it) } ?: Kiosk.startUrl
        card.showRetrying()
        web?.loadUrl(target)
    }

    private val retry = Runnable { retryNow() }

    private fun focusPage() {
        // A window that comes back to the front must not take the keys from the box somebody types in.
        if (card.visible) return
        val view = web ?: return
        if (!view.hasFocus()) view.requestFocus(View.FOCUS_DOWN)
    }

    fun applyScreen(on: Boolean) {
        if (on) {
            window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        } else {
            window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun buildWebView() {
        val view = WebView(this)
        web = view
        with(view.settings) {
            javaScriptEnabled = true
            domStorageEnabled = true
            mediaPlaybackRequiresUserGesture = false
            textZoom = 100
            allowFileAccess = false
            allowContentAccess = false
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            javaScriptCanOpenWindowsAutomatically = false
            setSupportMultipleWindows(false)
            setGeolocationEnabled(false)
            safeBrowsingEnabled = false
            userAgentString = "$userAgentString PrometheyaKiosk/${BuildConfig.VERSION_NAME}"
        }
        CookieManager.getInstance().apply {
            setAcceptCookie(true)
            setAcceptThirdPartyCookies(view, false)
        }
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG)
        view.isFocusable = true
        view.isFocusableInTouchMode = true
        view.webViewClient = Client()
        view.webChromeClient = Chrome()
        view.setDownloadListener { _, _, _, _, _ -> /* nothing on the station page downloads */ }
        attachBridge(view)
        root.addView(view, 0, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
    }

    /** The bridge exists only for frames of our origin: the WebView itself enforces it (P-144 D4). */
    private fun attachBridge(view: WebView) {
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            Log.w(TAG, "this WebView has no message listener: the page runs as in a bare browser")
            return
        }
        WebViewCompat.addWebMessageListener(view, BRIDGE_NAME, setOf(Kiosk.origin.text)) {
                source: WebView, message: WebMessageCompat, sourceOrigin: Uri, isMainFrame: Boolean, reply: JavaScriptReplyProxy ->
            // Our page has no frames; a frame of our own origin gets no bridge either. Which
            // documents exist at all is the load gate's question (P-154 D2.4), not this one's.
            if (!isMainFrame || !Kiosk.origin.owns(sourceOrigin.toString())) return@addWebMessageListener
            proxy = reply
            val text = message.data ?: return@addWebMessageListener
            val answer = when (val decoded = Messages.decode(text)) {
                is Messages.Decoded.Refused -> decoded.reply
                is Messages.Decoded.Ok -> try {
                    bridge.handle(decoded.request)
                } catch (e: Exception) {
                    Log.w(TAG, "call ${decoded.request.call} failed", e)
                    Messages.error(decoded.request.id, Messages.E_FAILED)
                }
            }
            reply.postMessage(answer)
        }
    }

    fun pushEvent(name: String, fields: Map<String, Any?>) {
        val channel = proxy ?: return
        try {
            channel.postMessage(Messages.event(name, fields))
        } catch (e: Exception) {
            Log.w(TAG, "event $name not delivered", e)
        }
    }

    private fun rebuildWebView() {
        val old = web
        web = null
        proxy = null
        if (old != null) {
            root.removeView(old)
            old.destroy()
        }
        buildWebView()
        loadStart()
    }

    private fun onMainFrameFailed(url: String?) {
        loadFailed = true
        pageLoaded = false
        failedUrl = url
        val delay = RETRY_MS[failures.coerceAtMost(RETRY_MS.size - 1)]
        failures++
        Kiosk.main.removeCallbacks(retry)
        Kiosk.main.postDelayed(retry, delay)
        card.show(System.currentTimeMillis() + delay)
    }

    private inner class Client : WebViewClient() {
        /**
         * Every request passes here, whatever its method; a main-frame document outside
         * `/station` gets an empty 403 and the page goes back. Called off the main thread.
         */
        override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
            if (!request.isForMainFrame) return null
            val url = request.url.toString()
            if (Kiosk.origin.mayLoad(url)) return null
            Log.i(TAG, "main-frame load refused: ${request.method} ${request.url.scheme}://${request.url.host}${request.url.path}")
            Kiosk.main.post { loadStart() }
            return WebResourceResponse("text/plain", "utf-8", 403, "Forbidden", emptyMap(), ByteArrayInputStream(ByteArray(0)))
        }

        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            // Refused, not handed to another app: no browser, no intent:, no tel:.
            val url = request.url.toString()
            val allowed = if (request.isForMainFrame) Kiosk.origin.mayLoad(url) else Kiosk.origin.owns(url)
            if (!allowed) Log.i(TAG, "navigation refused: ${request.url.scheme}://${request.url.host}${request.url.path}")
            return !allowed
        }

        override fun onPageStarted(view: WebView, url: String?, favicon: Bitmap?) {
            loadFailed = false
            if (!Kiosk.origin.mayLoad(url)) {
                // A load we did not allow (it cannot happen through the checks above): back to ours.
                view.stopLoading()
                view.loadUrl(Kiosk.startUrl)
            }
        }

        override fun onPageFinished(view: WebView, url: String?) {
            if (loadFailed) return
            pageLoaded = true
            failures = 0
            failedUrl = null
            Kiosk.main.removeCallbacks(retry)
            if (card.visible) {
                card.hide()
            }
            focusPage()
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (request.isForMainFrame) onMainFrameFailed(request.url.toString())
        }

        override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
            // A deploy's 502 is a failed load, not a page to leave on the bench.
            if (request.isForMainFrame && response.statusCode >= 500) onMainFrameFailed(request.url.toString())
        }

        @SuppressLint("WebViewClientOnReceivedSslError")
        override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
            handler.cancel()
            if (Kiosk.origin.owns(error.url)) onMainFrameFailed(error.url)
        }

        override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
            Log.w(TAG, "renderer gone (crash=${detail.didCrash()}): rebuilding the page")
            if (view === web) Kiosk.main.post { rebuildWebView() }
            return true
        }
    }

    private class Chrome : WebChromeClient() {
        override fun onPermissionRequest(request: PermissionRequest) = request.deny()

        override fun onGeolocationPermissionsShowPrompt(origin: String?, callback: GeolocationPermissions.Callback) =
            callback.invoke(origin, false, false)
    }

    // -- the lock --------------------------------------------------------------

    fun inLockTask(): Boolean =
        getSystemService(ActivityManager::class.java).lockTaskModeState != ActivityManager.LOCK_TASK_MODE_NONE

    private fun enterLockTask() {
        if (inLockTask()) return
        val dpm = Policies.dpm(this)
        if (!dpm.isLockTaskPermitted(packageName)) return
        try {
            startLockTask()
        } catch (e: Exception) {
            Log.w(TAG, "lock task refused", e)
        }
    }

    /**
     * «Т-14f»: a shell started anew inside door 1's window is locked by Android itself
     * (`if_whitelisted` in the manifest), whatever [onResume] thinks. Android reports the
     * lock a moment after the start, so the second look is a second later; past that,
     * [guardLock] looks every 30 s.
     */
    private fun stayOutOfLockTask() {
        leaveLockTask()
        Kiosk.main.postDelayed({ if (Kiosk.unlocked) leaveLockTask() }, FRESH_START_MS)
    }

    fun leaveLockTask() {
        if (!inLockTask()) return
        try {
            stopLockTask()
        } catch (e: Exception) {
            Log.w(TAG, "could not leave lock task", e)
        }
    }

    /**
     * A lock nobody permits. Android locks a fresh start of ours (`if_whitelisted`) and reports it a
     * moment later; when a retire empties the allowlist in between, Android 14 neither lets the task
     * go nor lets anything else open, and only a restart of the tablet would end it. A page a person
     * pinned by hand is `PINNED`, not this, and stays.
     *
     * A kiosk that is on may hear «not permitted» too: Android 14 keeps two lists and a flag Google
     * turns from afar says which one is read, and an enrolment over a stray lock may have set none.
     * That lock is ours: the rules are set again and it stays.
     */
    fun leaveStrayLock() {
        val state = getSystemService(ActivityManager::class.java).lockTaskModeState
        if (state != ActivityManager.LOCK_TASK_MODE_LOCKED) return
        if (Policies.dpm(this).isLockTaskPermitted(packageName)) return
        if (Policies.inForce(this)) {
            Log.w(TAG, "our own lock task, and Android does not permit it: setting the rules again")
            Policies.apply(this)
            return
        }
        Log.w(TAG, "in a lock task nobody permits: leaving it")
        leaveLockTask()
    }

    /** Android's bars: hidden in the kiosk, back in door 1's window («Т-14f») and on a tablet the shell does not own. */
    @Suppress("DEPRECATION")
    fun dressSystemBars() {
        val shown = Kiosk.unlocked || !Policies.isOwner(this)
        if (Build.VERSION.SDK_INT >= 30) {
            window.insetsController?.let {
                if (shown) {
                    it.show(WindowInsets.Type.systemBars())
                    return
                }
                it.hide(WindowInsets.Type.systemBars())
                it.systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            }
        } else if (shown) {
            window.decorView.systemUiVisibility = View.SYSTEM_UI_FLAG_VISIBLE
        } else {
            window.decorView.systemUiVisibility = (
                View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY or View.SYSTEM_UI_FLAG_FULLSCREEN or
                    View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or View.SYSTEM_UI_FLAG_LAYOUT_STABLE or
                    View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN or View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                )
        }
    }

    // -- recovery (P-144 D7) ---------------------------------------------------

    /** Five minutes without `alive` from a page that has ever sent one: reload it. */
    private val watchdog: Runnable = object : Runnable {
        override fun run() {
            val now = System.currentTimeMillis()
            if (Kiosk.store.pageSpeaksAlive && pageLoaded && !card.visible &&
                Kiosk.lastAliveMs > 0 && now - Kiosk.lastAliveMs > SILENT_PAGE_MS
            ) {
                Log.w(TAG, "the page has been silent for five minutes: reloading")
                Kiosk.lastAliveMs = now
                loadStart()
            }
            if (Kiosk.lastAliveMs == 0L) Kiosk.lastAliveMs = now
            guardLock()
            Kiosk.main.postDelayed(this, WATCHDOG_MS)
        }
    }

    /**
     * Every 30 s: a door past its time (its alarm lost or late) closes, a tablet
     * out of the lock task with no door open goes back into it -- whatever let it
     * out -- and one locked inside an open window, or with no owner to permit it, leaves it.
     */
    private fun guardLock() {
        if (Kiosk.store.window.isStale(SystemClock.elapsedRealtime(), Kiosk.boot)) {
            Log.w(TAG, "a door outlived its window: relocking")
            Doors.relock(this)
        } else if (!Kiosk.unlocked && !inLockTask() && Policies.inForce(this)) {
            Log.w(TAG, "out of the lock task with no door open: relocking")
            Doors.relock(this)
        } else if (Kiosk.unlocked && inLockTask()) {
            Log.w(TAG, "in the lock task inside an open window: leaving it")
            leaveLockTask()
        } else {
            leaveStrayLock()
        }
    }

    companion object {
        private const val TAG = "PrometheyaKiosk"
        const val BRIDGE_NAME = "PrometheyaKiosk"
        private val RETRY_MS = longArrayOf(5_000, 15_000, 60_000)
        private const val SILENT_PAGE_MS = 5 * 60_000L
        private const val WATCHDOG_MS = 30_000L

        /** By then Android has put a fresh start into the lock task and says so. */
        const val FRESH_START_MS = 1_000L
    }
}
