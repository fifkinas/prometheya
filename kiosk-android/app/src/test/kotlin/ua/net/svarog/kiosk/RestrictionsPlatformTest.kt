package ua.net.svarog.kiosk

import android.os.UserManager
import kotlin.test.Test
import kotlin.test.assertEquals
import ua.net.svarog.kiosk.core.Restrictions

/**
 * The core list is plain strings so it can be tested on the JVM; this holds each
 * one equal to the platform constant it stands for (P-154 D1.2). The constants are
 * compile-time strings, so the android.jar stubs answer them without a device.
 */
class RestrictionsPlatformTest {
    @Test
    fun `every restriction string equals its UserManager constant`() {
        val pairs = listOf(
            Restrictions.SAFE_BOOT to UserManager.DISALLOW_SAFE_BOOT,
            Restrictions.ADD_USER to UserManager.DISALLOW_ADD_USER,
            Restrictions.MOUNT_PHYSICAL_MEDIA to UserManager.DISALLOW_MOUNT_PHYSICAL_MEDIA,
            Restrictions.USB_FILE_TRANSFER to UserManager.DISALLOW_USB_FILE_TRANSFER,
            Restrictions.INSTALL_UNKNOWN_SOURCES to UserManager.DISALLOW_INSTALL_UNKNOWN_SOURCES,
            Restrictions.FACTORY_RESET to UserManager.DISALLOW_FACTORY_RESET,
            Restrictions.NETWORK_RESET to UserManager.DISALLOW_NETWORK_RESET,
            Restrictions.CONFIG_DATE_TIME to UserManager.DISALLOW_CONFIG_DATE_TIME,
            Restrictions.MODIFY_ACCOUNTS to UserManager.DISALLOW_MODIFY_ACCOUNTS,
            Restrictions.CONFIG_CREDENTIALS to UserManager.DISALLOW_CONFIG_CREDENTIALS,
            Restrictions.APPS_CONTROL to UserManager.DISALLOW_APPS_CONTROL,
            Restrictions.CONFIG_VPN to UserManager.DISALLOW_CONFIG_VPN,
            Restrictions.SYSTEM_ERROR_DIALOGS to UserManager.DISALLOW_SYSTEM_ERROR_DIALOGS,
            Restrictions.CREATE_WINDOWS to UserManager.DISALLOW_CREATE_WINDOWS,
            Restrictions.CONFIG_PRIVATE_DNS to UserManager.DISALLOW_CONFIG_PRIVATE_DNS,
            Restrictions.CONFIG_LOCATION to UserManager.DISALLOW_CONFIG_LOCATION,
            Restrictions.DEBUGGING_FEATURES to UserManager.DISALLOW_DEBUGGING_FEATURES,
            Restrictions.INSTALL_APPS to UserManager.DISALLOW_INSTALL_APPS,
            Restrictions.ADJUST_VOLUME to UserManager.DISALLOW_ADJUST_VOLUME,
            Restrictions.CONFIG_WIFI to UserManager.DISALLOW_CONFIG_WIFI,
            Restrictions.CONFIG_BLUETOOTH to UserManager.DISALLOW_CONFIG_BLUETOOTH,
            Restrictions.CHANGE_WIFI_STATE to UserManager.DISALLOW_CHANGE_WIFI_STATE,
            Restrictions.ADD_WIFI_CONFIG to UserManager.DISALLOW_ADD_WIFI_CONFIG,
        )
        for ((ours, platform) in pairs) assertEquals(platform, ours)
    }

    @Test
    fun `the release list never holds what the plan forbids`() {
        val list = Restrictions.always(34, release = true)
        val forbidden = setOf(
            UserManager.DISALLOW_INSTALL_APPS, UserManager.DISALLOW_ADJUST_VOLUME,
            UserManager.DISALLOW_CONFIG_WIFI, UserManager.DISALLOW_CONFIG_BLUETOOTH,
            UserManager.DISALLOW_CHANGE_WIFI_STATE, UserManager.DISALLOW_ADD_WIFI_CONFIG,
        )
        assertEquals(emptySet(), list.toSet() intersect forbidden)
    }
}
