package ua.net.svarog.kiosk.core

import java.io.InputStream
import java.security.MessageDigest
import java.time.Instant

/**
 * A newer shell the site announces (P-144 D8): `shell: {version_code, sha256,
 * path}`. The path is the site's own -- `/kiosk/<name>.apk` and nothing else --
 * resolved against the one origin; the hash is checked before the installer
 * sees a byte. Android itself then refuses an APK not signed with our key.
 */
data class ShellOffer(val versionCode: Long, val sha256: String, val path: String) {
    companion object {
        const val DEFAULT_PATH = "/kiosk/prometheya-kiosk.apk"
        private val SHA = Regex("^[0-9a-f]{64}$")
        private val PATH = Regex("^/kiosk/[A-Za-z0-9._-]{1,80}\\.apk$")

        fun decode(shell: Map<String, Any?>): ShellOffer? {
            val code = shell.long("version_code") ?: return null
            val sha = shell.str("sha256")?.lowercase() ?: return null
            val path = shell.str("path") ?: DEFAULT_PATH
            if (code <= 0 || !SHA.matches(sha) || !PATH.matches(path) || ".." in path) return null
            return ShellOffer(code, sha, path)
        }
    }

    fun isNewerThan(current: Long): Boolean = versionCode > current

    /** The form the shell keeps across a restart, and decodes again with [decode]. */
    fun encode(): Map<String, Any?> = linkedMapOf("version_code" to versionCode, "sha256" to sha256, "path" to path)
}

object Updates {
    /**
     * An update is installed only while nobody is using the table (P-144 D8):
     * the screen is dark by the plan, or no worker is seated.
     */
    fun mayInstall(screenDark: Boolean, seated: Boolean?): Boolean = screenDark || seated == false

    fun sha256Hex(input: InputStream): String {
        val digest = MessageDigest.getInstance("SHA-256")
        val buffer = ByteArray(64 * 1024)
        while (true) {
            val n = input.read(buffer)
            if (n < 0) break
            digest.update(buffer, 0, n)
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }
}

/**
 * Everything `setScreenPlan` may carry -- the beat answer's parts the shell
 * acts on: `{screen, usb?: {ignore: ['vvvv:pppp', ...]}, shell_mark?}`.
 * A part that is absent or malformed leaves the shell's last one in place.
 *
 * P-154 D2.1: `pin` and `shell` are no longer taken from the page. The PIN
 * record and the update offer arrive only in the answer to the shell's own
 * request ([ShellAnswer]); a page that still sends them is answered
 * `accepted: false` for both and nothing is kept. `shell_mark` is the server's
 * short note that something waits on that route -- the shell only asks.
 */
data class KioskPlan(
    val screen: ScreenPlan?,
    val usbIgnore: Set<String>?,
    val shellMark: String?,
) {
    companion object {
        private val PAIR = Regex("^[0-9a-f]{4}:[0-9a-f]{4}$")
        private val MARK = Regex("^[A-Za-z0-9._:-]{1,64}$")

        fun decode(args: Map<String, Any?>, receivedAt: Instant): KioskPlan = KioskPlan(
            screen = args.obj("screen")?.let { ScreenPlan.decode(it, receivedAt) },
            usbIgnore = args.obj("usb")?.list("ignore")?.let { raw ->
                raw.mapNotNull { (it as? String)?.lowercase()?.takeIf { p -> PAIR.matches(p) } }.toSet()
            },
            shellMark = args.str("shell_mark")?.takeIf { MARK.matches(it) },
        )
    }
}
