package ua.net.svarog.kiosk

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder

/**
 * Holds the process while the screen is dark so the page keeps beating
 * (P-144 D6); the notification is the price Android asks for a foreground
 * service, at the lowest importance. Android starts it again by itself after a
 * kill, so a «Зняти кіоск» cut short is finished here too; on a tablet the shell
 * does not own it stops, or a retired shell would never end and would keep its
 * location permission (P-234 A2).
 *
 * That start by Android itself also brings the shell's screen back. The Home button
 * in door 1's window leaves the launcher open behind the shell («Т-14f»), and after a
 * crash of the shell Android shows what is left there, not HOME: an unlocked desktop.
 */
class KeepAliveService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        Kiosk.init(this)
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(
            NotificationChannel(CHANNEL, getString(R.string.notify_channel), NotificationManager.IMPORTANCE_MIN),
        )
        val notification = Notification.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.stat_notify_sync_noanim)
            .setContentTitle(getString(R.string.app_name))
            .setContentText(getString(R.string.notify_text))
            .setOngoing(true)
            .build()
        if (Build.VERSION.SDK_INT >= 34) {
            startForeground(ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(ID, notification)
        }
        if (Doors.finishRetire(this) || !Policies.isOwner(this)) {
            stopSelf()
            return START_NOT_STICKY
        }
        // No intent: the process was killed and Android started the service again.
        if (intent == null && Kiosk.activity == null && !Kiosk.unlocked) {
            Policies.step("the screen after a crash") {
                startActivity(Intent(this, KioskActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            }
        }
        return START_STICKY
    }

    companion object {
        private const val CHANNEL = "kiosk"
        private const val ID = 1

        fun start(context: Context) {
            try {
                context.startForegroundService(Intent(context, KeepAliveService::class.java))
            } catch (e: Exception) {
                android.util.Log.w("PrometheyaKiosk", "keep-alive service refused", e)
            }
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, KeepAliveService::class.java))
        }
    }
}
