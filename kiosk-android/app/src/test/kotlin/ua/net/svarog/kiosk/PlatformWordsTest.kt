package ua.net.svarog.kiosk

import android.Manifest
import android.os.BatteryManager
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import ua.net.svarog.kiosk.core.PlaceGrant

/** «Т-17a»: the core's plain strings and the battery's words against the platform's constants. */
class PlatformWordsTest {
    @Test
    fun `the battery says whether it is really charging`() {
        assertEquals("charging", batteryWord(BatteryManager.BATTERY_STATUS_CHARGING))
        assertEquals("full", batteryWord(BatteryManager.BATTERY_STATUS_FULL))
        assertEquals("not_charging", batteryWord(BatteryManager.BATTERY_STATUS_NOT_CHARGING))
        assertEquals("discharging", batteryWord(BatteryManager.BATTERY_STATUS_DISCHARGING))
        assertNull(batteryWord(BatteryManager.BATTERY_STATUS_UNKNOWN))
        assertNull(batteryWord(-1), "no answer from Android")
    }

    @Test
    fun `the permissions the core names are Android's`() {
        assertEquals(Manifest.permission.ACCESS_FINE_LOCATION, PlaceGrant.FINE)
        assertEquals(Manifest.permission.ACCESS_COARSE_LOCATION, PlaceGrant.COARSE)
    }
}
