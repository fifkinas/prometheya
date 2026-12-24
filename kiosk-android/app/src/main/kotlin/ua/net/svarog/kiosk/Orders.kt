package ua.net.svarog.kiosk

import android.content.Context
import android.content.Intent
import android.os.PowerManager
import android.os.SystemClock
import android.util.Log
import android.webkit.CookieManager
import java.util.concurrent.Executors
import ua.net.svarog.kiosk.core.MarkGate
import ua.net.svarog.kiosk.core.OrdersClient
import ua.net.svarog.kiosk.core.Part
import ua.net.svarog.kiosk.core.PinRecord
import ua.net.svarog.kiosk.core.RetireCard
import ua.net.svarog.kiosk.core.SeenCommands
import ua.net.svarog.kiosk.core.ShellCommand
import ua.net.svarog.kiosk.core.ShellOffer

/**
 * P-154 D2.2 -- the shell asks the server for its orders itself. What opens,
 * retires or re-keys a tablet (door 1, «Зняти кіоск», the PIN record, the update
 * offer) arrives only here; the page can make the shell ask, never tell it.
 *
 * When it asks: at start; when the page hands it a `shell_mark` it has not
 * served (not oftener than once in 20 s); every five minutes while the screen is
 * lit; at each screen boundary. Until the server's route exists (wave 2, brief
 * 3S) a 404 means «no orders», and that is logged once, not on every ask.
 * Everything here runs on the main thread except the request itself.
 */
object Orders {
    private const val TAG = "PrometheyaKiosk"

    /** The beat routes' prefix: the orders route sits beside `tablet-beat`, the ack under it. */
    const val PREFIX = "/api/v1/production/station"
    private const val LIT_ASK_MS = 5 * 60_000L

    private val worker = Executors.newSingleThreadExecutor()
    private val gate = MarkGate()
    private val seen = SeenCommands()
    private var asking = false
    private var looping = false
    private var markAsk: Runnable? = null
    private var lastOutcome: String? = null

    // Https always, but for the debug emulator origin of «Т-14e» (`Origin.cleartext`).
    private val client: OrdersClient by lazy {
        OrdersClient(Kiosk.origin.resolve(PREFIX), requireHttps = !Kiosk.origin.cleartext)
    }

    fun ask(context: Context, reason: String) {
        if (asking) return
        asking = true
        gate.asked(SystemClock.elapsedRealtime())
        val app = context.applicationContext
        val cookie = cookie()
        val deviceId = Kiosk.store.deviceId
        val ap = AccessPoint.report(app)
        worker.execute {
            val fetched = try {
                client.fetch(deviceId, cookie, ap)
            } catch (e: Exception) {
                OrdersClient.Fetched.Refused("error ${e.javaClass.simpleName}")
            }
            Kiosk.main.post {
                asking = false
                take(app, fetched, reason)
            }
        }
    }

    /** The page passed a `shell_mark` on with its screen plan. */
    fun onMark(context: Context, mark: String) {
        val wait = gate.onMark(mark, SystemClock.elapsedRealtime()) ?: return
        val app = context.applicationContext
        markAsk?.let { Kiosk.main.removeCallbacks(it) }
        if (wait == 0L) {
            markAsk = null
            ask(app, "mark")
            return
        }
        val later = Runnable {
            markAsk = null
            ask(app, "mark")
        }
        markAsk = later
        Kiosk.main.postDelayed(later, wait)
    }

    /** Every five minutes while the screen is lit; started once per process. */
    fun startLitAsks(context: Context) {
        if (looping) return
        looping = true
        val app = context.applicationContext
        val power = app.getSystemService(PowerManager::class.java)
        val tick = object : Runnable {
            override fun run() {
                if (power.isInteractive) ask(app, "lit")
                Kiosk.main.postDelayed(this, LIT_ASK_MS)
            }
        }
        Kiosk.main.postDelayed(tick, LIT_ASK_MS)
    }

    private fun take(context: Context, fetched: OrdersClient.Fetched, reason: String) {
        when (fetched) {
            is OrdersClient.Fetched.Orders -> {
                note("answered")
                apply(context, fetched.answer.pin, fetched.answer.shell)
                for (command in fetched.answer.commands) {
                    if (seen.firstTime(command.id)) act(context, command)
                }
            }
            is OrdersClient.Fetched.None -> note("no orders (404)")
            is OrdersClient.Fetched.Refused -> {
                gate.failed()
                note("refused: ${fetched.reason} (asked at $reason)")
            }
        }
    }

    /** One line when the outcome changes, never one per ask. */
    private fun note(outcome: String) {
        if (outcome == lastOutcome) return
        lastOutcome = outcome
        Log.i(TAG, "orders route: $outcome")
    }

    private fun apply(context: Context, pin: Part<PinRecord>, shell: Part<ShellOffer>) {
        when (pin) {
            is Part.Put<PinRecord> -> Kiosk.store.savePin(pin.value)
            Part.Clear -> Kiosk.store.savePin(null)
            Part.Keep -> Unit
        }
        when (shell) {
            is Part.Put<ShellOffer> -> {
                Kiosk.store.saveShell(shell.value)
                Updater.consider(context, shell.value)
            }
            Part.Clear -> Kiosk.store.saveShell(null)
            Part.Keep -> Unit
        }
    }

    private fun act(context: Context, command: ShellCommand) {
        if (!Policies.isOwner(context)) {
            ack(command.id, OrdersClient.ACK_FAILED, "not_device_owner")
            return
        }
        when (command.kind) {
            ShellCommand.OPEN_TABLET -> {
                val minutes = (command.minutes ?: Doors.MAX_UNLOCK_MINUTES).coerceIn(1, Doors.MAX_UNLOCK_MINUTES)
                Doors.unlock(context, minutes)
                ack(command.id, OrdersClient.ACK_DONE, "")
            }
            ShellCommand.RETIRE_KIOSK -> showRetire(context, command.id)
            else -> ack(command.id, OrdersClient.ACK_FAILED, "unknown_kind")
        }
    }

    /**
     * P-154 D2.3: the card for its ten minutes. It lights a dark screen as a touch
     * would, so the person sent to the tablet finds it waiting. A newer order
     * replaces an older card -- the server's box holds one command per tablet.
     */
    private fun showRetire(context: Context, commandId: String) {
        Kiosk.retireCard = RetireCard(commandId, SystemClock.elapsedRealtime())
        Kiosk.noteActivity()
        val activity = Kiosk.activity
        if (activity != null) {
            activity.showRetireCard()
        } else {
            context.startActivity(
                Intent(context, KioskActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT),
            )
        }
    }

    /** The card's end: `done` after the three-second hold, `declined`, or `expired`. */
    fun retireDecided(context: Context, card: RetireCard, status: String) {
        if (Kiosk.retireCard != card) return
        Kiosk.retireCard = null
        val app = context.applicationContext
        ack(card.commandId, status, "") {
            if (status == OrdersClient.ACK_DONE) Doors.retire(app)
        }
    }

    /** The answer goes back natively by the beat's ack route; [then] runs on the main thread after it, whatever came of it. */
    private fun ack(commandId: String, status: String, error: String, then: (() -> Unit)? = null) {
        val cookie = cookie()
        val deviceId = Kiosk.store.deviceId
        worker.execute {
            val acked = try {
                client.ack(deviceId, commandId, status, error, cookie)
            } catch (e: Exception) {
                OrdersClient.Acked.Refused("error ${e.javaClass.simpleName}")
            }
            if (acked is OrdersClient.Acked.Refused) Log.w(TAG, "ack $status not taken: ${acked.reason}")
            if (then != null) Kiosk.main.post { then() }
        }
    }

    /** The kiosk cookie as the WebView holds it (HttpOnly included); read on the main thread. */
    private fun cookie(): String? = try {
        CookieManager.getInstance().getCookie(client.ordersUrl)
    } catch (e: Exception) {
        null
    }
}
