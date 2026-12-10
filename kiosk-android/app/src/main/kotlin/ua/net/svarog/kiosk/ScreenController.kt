package ua.net.svarog.kiosk

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.PowerManager
import android.os.SystemClock
import java.time.Instant
import ua.net.svarog.kiosk.core.ScreenClock
import ua.net.svarog.kiosk.core.ScreenTarget

/**
 * The screen by the site's plan («Т-13», P-144 D6): the native side keeps the
 * last plan, flips by an exact alarm at each boundary, darkens with `lockNow()`
 * and lights by starting the activity with `setTurnScreenOn` under a short wake
 * lock. The WebView is never paused, so the page keeps beating in the dark.
 */
object ScreenController {
    const val ACTION_BOUNDARY = "ua.net.svarog.kiosk.SCREEN_BOUNDARY"
    const val EXTRA_WAKE = "wake"

    fun current(now: Instant = Instant.now()): ScreenTarget {
        val target = ScreenClock.target(Kiosk.store.screenPlan(), now)
        val last = Kiosk.lastActivityMs.takeIf { it > 0 }?.let { Instant.ofEpochMilli(it) }
        return ScreenClock.effective(target, last, now)
    }

    fun evaluate(context: Context) {
        val target = current()
        Kiosk.screenWanted = target.want
        Kiosk.activity?.applyScreen(target.want)
        val power = context.getSystemService(PowerManager::class.java)
        if (target.want) {
            if (!power.isInteractive) wake(context)
        } else if (power.isInteractive && !Kiosk.windowOpen &&Policies.isOwner(context)) {
            Policies.step("lockNow") { Policies.dpm(context).lockNow() }
        }
        arm(context, target.until)
        Updater.maybeInstall(context)
    }

    @Suppress("DEPRECATION")
    private fun wake(context: Context) {
        val power = context.getSystemService(PowerManager::class.java)
        Kiosk.ownWakeAtMs = SystemClock.elapsedRealtime()
        val lock = power.newWakeLock(
            PowerManager.SCREEN_BRIGHT_WAKE_LOCK or PowerManager.ACQUIRE_CAUSES_WAKEUP,
            "prometheya:wake",
        )
        lock.acquire(10_000)
        context.startActivity(
            Intent(context, KioskActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_REORDER_TO_FRONT)
                .putExtra(EXTRA_WAKE, true),
        )
    }

    private fun arm(context: Context, until: Instant?) {
        val am = context.getSystemService(AlarmManager::class.java)
        val pi = PendingIntent.getBroadcast(
            context, 1,
            Intent(context, AlarmReceiver::class.java).setAction(ACTION_BOUNDARY),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        if (until == null) {
            am.cancel(pi)
            return
        }
        // Half a second past the boundary, so the clock is surely on the new side of it.
        val at = maxOf(until.toEpochMilli() + 500, System.currentTimeMillis() + 1_000)
        Doors.exact(am, at, pi)
    }
}
