package ua.net.svarog.kiosk.core

/**
 * P-154 D1.2 -- one list of user restrictions, always on. Not «for the window»:
 * a restriction lifted and set again is one that a single crash leaves lifted.
 * `Policies.apply` sets exactly this list and `Doors.retire` lifts exactly it.
 * The one exception is [CONFIG_LOCATION] ([liftedInWindow]).
 *
 * The values are Android's own `UserManager.DISALLOW_*` strings, kept here so the
 * list is tested on the JVM; the app's unit test holds each one equal to the
 * platform constant of the same name.
 */
object Restrictions {
    // Today's five (P-144 D2).
    const val SAFE_BOOT = "no_safe_boot"
    const val ADD_USER = "no_add_user"
    const val MOUNT_PHYSICAL_MEDIA = "no_physical_media"
    const val USB_FILE_TRANSFER = "no_usb_file_transfer"
    const val INSTALL_UNKNOWN_SOURCES = "no_install_unknown_sources"

    // P-154 D1.2: what door 1's Settings must not reach.
    const val FACTORY_RESET = "no_factory_reset"
    const val NETWORK_RESET = "no_network_reset"
    const val CONFIG_DATE_TIME = "no_config_date_time"
    const val MODIFY_ACCOUNTS = "no_modify_accounts"
    const val CONFIG_CREDENTIALS = "no_config_credentials"
    const val APPS_CONTROL = "no_control_apps"
    const val CONFIG_VPN = "no_config_vpn"
    const val SYSTEM_ERROR_DIALOGS = "no_system_error_dialogs"
    const val CREATE_WINDOWS = "no_create_windows"

    /** Android 10+: a private DNS typed by a helpful hand would break the plant's split DNS. */
    const val CONFIG_PRIVATE_DNS = "disallow_config_private_dns"
    const val CONFIG_PRIVATE_DNS_SINCE_SDK = 29

    /**
     * Android 11+ («Т-17a», P-234 D1): location stays switched on, because without it
     * Android hides the access point's id. The owner's own call still works under it.
     * Lifted for door 1's ten minutes (A9): Google's accuracy switch lives behind it.
     */
    const val CONFIG_LOCATION = "no_config_location"

    /** A release build only; the bench's debug build keeps adb. */
    const val DEBUGGING_FEATURES = "no_debugging_features"

    // Never in the list, each for its reason (P-154 D1.2).
    /** Would stop the shell's own update through `PackageInstaller`. */
    const val INSTALL_APPS = "no_install_apps"

    /** Mutes the device, and with it the scan tone. */
    const val ADJUST_VOLUME = "no_adjust_volume"

    /** Door 1 exists for exactly these: a network the card cannot join, a Bluetooth scanner to pair. */
    const val CONFIG_WIFI = "no_config_wifi"
    const val CONFIG_BLUETOOTH = "no_config_bluetooth"

    /** Android 13 only, and of no use once Settings is closed. */
    const val CHANGE_WIFI_STATE = "no_change_wifi_state"
    const val ADD_WIFI_CONFIG = "no_add_wifi_config"

    val TODAY_FIVE: List<String> = listOf(
        SAFE_BOOT, ADD_USER, MOUNT_PHYSICAL_MEDIA, USB_FILE_TRANSFER, INSTALL_UNKNOWN_SOURCES,
    )

    val ADDED: List<String> = listOf(
        FACTORY_RESET, NETWORK_RESET, CONFIG_DATE_TIME, MODIFY_ACCOUNTS, CONFIG_CREDENTIALS,
        APPS_CONTROL, CONFIG_VPN, SYSTEM_ERROR_DIALOGS, CREATE_WINDOWS,
    )

    val NEVER: Set<String> = setOf(
        INSTALL_APPS, ADJUST_VOLUME, CONFIG_WIFI, CONFIG_BLUETOOTH, CHANGE_WIFI_STATE, ADD_WIFI_CONFIG,
    )

    /** The list for this device and build: what `Policies.apply` sets on every start. */
    fun always(sdk: Int, release: Boolean): List<String> = buildList {
        addAll(TODAY_FIVE)
        addAll(ADDED)
        if (sdk >= CONFIG_PRIVATE_DNS_SINCE_SDK) add(CONFIG_PRIVATE_DNS)
        if (sdk >= WifiPlace.SINCE_SDK) add(CONFIG_LOCATION)
        if (release) add(DEBUGGING_FEATURES)
    }

    /** What door 1 lifts for its ten minutes; its end and every later start set it again. */
    fun liftedInWindow(sdk: Int): List<String> =
        if (sdk >= WifiPlace.SINCE_SDK) listOf(CONFIG_LOCATION) else emptyList()

    /** What a start of the shell sets now: the whole list, less what an open window has lifted. */
    fun now(sdk: Int, release: Boolean, windowOpen: Boolean): List<String> =
        if (windowOpen) always(sdk, release) - liftedInWindow(sdk).toSet() else always(sdk, release)

    /**
     * What «Зняти кіоск» lifts: everything [always] can ever hold. A debug build
     * clears debugging anyway, so lifting it there changes nothing.
     */
    fun everything(sdk: Int): List<String> = always(sdk, release = true)
}
