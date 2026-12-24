package ua.net.svarog.kiosk

import android.app.Activity
import android.app.admin.DeviceAdminReceiver
import android.app.admin.DevicePolicyManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.os.Bundle
import android.util.Log

/**
 * The Device Owner's receiver. At the bench:
 * `adb shell dpm set-device-owner ua.net.svarog.kiosk/.AdminReceiver` (P-144 D10).
 */
class AdminReceiver : DeviceAdminReceiver() {
    override fun onEnabled(context: Context, intent: Intent) {
        // A new enrolment: whatever an old «Зняти кіоск» left behind is over.
        LockedStore(context).retiring = false
        Kiosk.init(context)
        Policies.apply(context)
    }

    override fun onProfileProvisioningComplete(context: Context, intent: Intent) {
        Kiosk.init(context)
        Policies.apply(context)
        context.startActivity(Intent(context, KioskActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }
}

/**
 * Android 12+ QR provisioning asks the admin app two questions and fails
 * without an answer (P-144 D2): which mode (a fully managed device), and
 * whether the policies are in place (they are applied here, then «yes»).
 */
class ProvisioningActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        when (intent?.action) {
            DevicePolicyManager.ACTION_GET_PROVISIONING_MODE -> setResult(
                RESULT_OK,
                Intent().putExtra(
                    DevicePolicyManager.EXTRA_PROVISIONING_MODE,
                    DevicePolicyManager.PROVISIONING_MODE_FULLY_MANAGED_DEVICE,
                ),
            )
            DevicePolicyManager.ACTION_ADMIN_POLICY_COMPLIANCE -> {
                Kiosk.init(this)
                Policies.apply(this)
                setResult(RESULT_OK)
            }
            else -> setResult(RESULT_CANCELED)
        }
        finish()
    }
}

/** The shell's own alarms (screen boundaries, the relock) and the installer's answer. */
class AlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        Kiosk.init(context)
        // P-234 A2: an alarm can be the first start after a «Зняти кіоск» cut short.
        if (Doors.finishRetire(context)) return
        when (intent.action) {
            ScreenController.ACTION_BOUNDARY -> {
                ScreenController.evaluate(context)
                // P-154 D2.2: each screen boundary is also a moment to ask for orders.
                Orders.ask(context, "boundary")
            }
            Doors.ACTION_RELOCK -> Doors.relock(context)
            Updater.ACTION_INSTALLED -> {
                val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)
                val message = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE)
                Updater.onInstallResult(context, status, message)
            }
        }
    }
}

/**
 * After a reboot or an update of the shell itself: the page, the plan's alarm, the
 * service. Direct-boot aware (P-154 D1.3): on `LOCKED_BOOT_COMPLETED`, before the
 * first unlock, only the screen-lock clear runs, from device-protected storage;
 * nothing touches credential-encrypted storage until `BOOT_COMPLETED`.
 */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        ScreenLock.keep(context)
        if (intent.action == Intent.ACTION_LOCKED_BOOT_COMPLETED) return
        Kiosk.init(context)
        Log.i("PrometheyaKiosk", "start after ${intent.action}")
        // P-234 A2: a «Зняти кіоск» cut short by the reboot ends here, and nothing is applied after it.
        if (Doors.finishRetire(context)) return
        // A door left open across a reboot or an update ends here: its alarm did not survive.
        Doors.closeWindow(context)
        Policies.apply(context)
        ScreenController.evaluate(context)
        context.startActivity(Intent(context, KioskActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }
}
