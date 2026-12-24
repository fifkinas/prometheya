package ua.net.svarog.kiosk

import android.app.admin.DevicePolicyManager
import android.content.Context
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.ConnectivityManager.NetworkCallback
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.wifi.SupplicantState
import android.net.wifi.WifiInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.os.PowerManager
import android.os.SystemClock
import android.provider.Settings
import android.util.Log
import androidx.annotation.RequiresApi
import ua.net.svarog.kiosk.core.PlaceGrant
import ua.net.svarog.kiosk.core.WifiPlace
import ua.net.svarog.kiosk.core.WifiPlaceKeeper

/**
 * «Т-17a» (P-234 D1): the Android half of [WifiPlaceKeeper] -- the access point's
 * id, signal and band by Android's notice and by the shell's own question. No
 * location service is asked for anything; the permission is held because Android
 * hides the id without it. Main thread only.
 */
object AccessPoint {
    private const val TAG = "PrometheyaKiosk"

    private val keeper = WifiPlaceKeeper(Build.VERSION.SDK_INT)
    private var watching = false

    /** Set by the activity's `onResume` and `onPause`: the half of the gate the power manager cannot tell. */
    var inFront = false

    /** Registers for Android's notice, once per process. */
    fun start(context: Context) {
        if (watching || Build.VERSION.SDK_INT < 31) return
        watching = true
        val app = context.applicationContext
        try {
            val wifi = NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI).build()
            app.getSystemService(ConnectivityManager::class.java).registerNetworkCallback(wifi, Notice(app), Kiosk.main)
        } catch (e: Exception) {
            Log.w(TAG, "no notice of a changed network", e)
        }
    }

    /**
     * The `ap` object of both roads: a fresh question inside the gate, the kept
     * reading outside it. A shell that is not the owner says nothing: it neither
     * holds the permission nor keeps the switch.
     */
    fun report(context: Context): Map<String, Any?>? {
        if (!Policies.isOwner(context)) return null
        val now = SystemClock.elapsedRealtime()
        keeper.read(interactive(context), inFront, now) { ask(context) }
        return keeper.report(now, granted(context), canGrant(context), locationOn(context))
    }

    private fun interactive(context: Context) = context.getSystemService(PowerManager::class.java).isInteractive

    @Suppress("DEPRECATION")
    private fun ask(context: Context): WifiPlace.Raw? = try {
        val info: WifiInfo? = context.applicationContext.getSystemService(WifiManager::class.java).connectionInfo
        if (info == null) {
            WifiPlace.Raw.NOT_JOINED
        } else {
            WifiPlace.Raw(info.supplicantState == SupplicantState.COMPLETED, info.bssid, info.rssi, info.frequency)
        }
    } catch (e: SecurityException) {
        null
    }

    private fun granted(context: Context): Boolean? =
        if (Build.VERSION.SDK_INT < WifiPlace.SINCE_SDK) {
            null
        } else {
            context.checkSelfPermission(PlaceGrant.FINE) == PackageManager.PERMISSION_GRANTED
        }

    /** Android 12+: whether the owner may grant it at all; the enrolment decides that for good. */
    private fun canGrant(context: Context): Boolean? =
        if (Build.VERSION.SDK_INT < 31) {
            null
        } else {
            try {
                context.getSystemService(DevicePolicyManager::class.java).canAdminGrantSensorsPermissions()
            } catch (e: Exception) {
                null
            }
        }

    /** The switch itself, read as a setting: no location service is asked. */
    @Suppress("DEPRECATION")
    private fun locationOn(context: Context): Boolean? =
        when (Settings.Secure.getInt(context.contentResolver, Settings.Secure.LOCATION_MODE, -1)) {
            -1 -> null
            Settings.Secure.LOCATION_MODE_OFF -> false
            else -> true
        }

    @RequiresApi(31)
    private class Notice(private val app: Context) : NetworkCallback(NetworkCallback.FLAG_INCLUDE_LOCATION_INFO) {
        private var joined: Network? = null

        override fun onCapabilitiesChanged(network: Network, capabilities: NetworkCapabilities) {
            val info = capabilities.transportInfo as? WifiInfo ?: return
            joined = network
            tell(WifiPlace.Raw(joined = true, info.bssid, info.rssi, info.frequency))
        }

        override fun onLost(network: Network) {
            // A tablet that moved may have joined the next network before it left this one.
            if (network != joined) return
            joined = null
            tell(WifiPlace.Raw.NOT_JOINED)
        }

        private fun tell(raw: WifiPlace.Raw) = keeper.told(interactive(app), inFront, SystemClock.elapsedRealtime(), raw)
    }
}
