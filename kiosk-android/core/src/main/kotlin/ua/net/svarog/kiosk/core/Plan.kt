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
 * acts on: `{screen, shell?, pin?, usb?: {ignore: ['vvvv:pppp', ...]}}`.
 * A part that is absent or malformed leaves the shell's last one in place.
 */
data class KioskPlan(
    val screen: ScreenPlan?,
    val shell: ShellOffer?,
    val pin: PinRecord?,
    val usbIgnore: Set<String>?,
) {
    companion object {
        private val PAIR = Regex("^[0-9a-f]{4}:[0-9a-f]{4}$")

        fun decode(args: Map<String, Any?>, receivedAt: Instant): KioskPlan = KioskPlan(
            screen = args.obj("screen")?.let { ScreenPlan.decode(it, receivedAt) },
            shell = args.obj("shell")?.let { ShellOffer.decode(it) },
            pin = args.obj("pin")?.let { PinRecord.decode(it) },
            usbIgnore = args.obj("usb")?.list("ignore")?.let { raw ->
                raw.mapNotNull { (it as? String)?.lowercase()?.takeIf { p -> PAIR.matches(p) } }.toSet()
            },
        )
    }
}
