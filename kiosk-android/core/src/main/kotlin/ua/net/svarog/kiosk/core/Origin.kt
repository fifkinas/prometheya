package ua.net.svarog.kiosk.core

import java.net.URI

/**
 * The one origin the shell serves (P-144 D3): `https://svarog.net.ua` in a
 * release build and by default in a debug one. Everything else -- a link, a
 * redirect, a frame's navigation -- is refused. Https only, with one exception:
 * the emulator smoke («Т-14e») builds a DEBUG shell whose origin is the
 * emulator's own address of the CI runner, `http://10.0.2.2:<port>`, and only
 * [parse] with `emulatorCleartext = true` (the app passes `BuildConfig.DEBUG`)
 * accepts it. A release build's origin is fixed in its build file and is https.
 */
class Origin private constructor(val scheme: String, val host: String, val port: Int) {
    /** «https://host» or «https://host:port», the form `addWebMessageListener` takes. */
    val text: String = if (port == defaultPort(scheme)) "$scheme://$host" else "$scheme://$host:$port"

    /** True only for the debug emulator origin: its native requests may then go without TLS. */
    val cleartext: Boolean get() = scheme == "http"

    fun owns(url: String?): Boolean {
        if (url == null) return false
        val uri = try {
            URI(url)
        } catch (e: Exception) {
            return false
        }
        if (!uri.scheme.equals(scheme, ignoreCase = true)) return false
        // A «user@» part has fooled more than one same-origin check; nothing of ours uses one.
        if (uri.rawUserInfo != null) return false
        val host = uri.host ?: return false
        val port = if (uri.port == -1) defaultPort(scheme) else uri.port
        return host.equals(this.host, ignoreCase = true) && port == this.port
    }

    /**
     * Ours, and at [prefix] or below it: `/station`, `/station/w1_0`, never
     * `/stationx` or `/vault/`. The same origin also serves the password vault's
     * web app and uploaded media; only the station page may speak to the bridge.
     */
    fun ownsPath(url: String?, prefix: String): Boolean {
        if (!owns(url)) return false
        val raw = try {
            URI(url)
        } catch (e: Exception) {
            return false
        }
        // `normalize()` folds `//` into `/`; a path the shell never builds is refused before it can.
        if (raw.rawPath?.contains("//") != false) return false
        val path = raw.normalize().rawPath ?: return false
        if (path.contains("..") || path.contains("%2e", ignoreCase = true)) return false
        return path == prefix || path.startsWith("$prefix/")
    }

    /**
     * P-154 D2.4 -- the gate is on the load, not on the message: a main-frame
     * document may load only if it is ours and at `/station` or below. The same
     * origin serves the vault's web app, uploaded files and `/panel`; none of
     * them ever runs inside a kiosk, so none can reach the bridge. Asked for
     * every main-frame request whatever its method (`shouldInterceptRequest`),
     * in `shouldOverrideUrlLoading` and in `onPageStarted`.
     */
    fun mayLoad(url: String?): Boolean = ownsPath(url, STATION_PATH)

    /** An absolute URL on this origin for a path the shell itself chose. */
    fun resolve(path: String): String {
        require(path.startsWith("/") && !path.startsWith("//")) { "path must be origin-relative" }
        return text + path
    }

    override fun toString(): String = text

    companion object {
        /** The station page: the one document a kiosk shows (`/station`, `/station/<code>`). */
        const val STATION_PATH = "/station"

        /** The CI runner as an Android emulator reaches it; no tablet on a LAN is ever given it. */
        const val EMULATOR_HOST = "10.0.2.2"

        private fun defaultPort(scheme: String): Int = if (scheme == "http") 80 else 443

        /**
         * Https only -- unless [emulatorCleartext] (a debug build) and the text is
         * exactly `http://10.0.2.2:<port>`, the emulator smoke's stub site.
         */
        fun parse(text: String, emulatorCleartext: Boolean = false): Origin {
            val uri = URI(text)
            val cleartext = uri.scheme == "http"
            require(uri.scheme == "https" || cleartext) { "the origin must be https: $text" }
            val host = uri.host
            require(!host.isNullOrEmpty()) { "the origin needs a host: $text" }
            require(uri.rawUserInfo == null && uri.rawQuery == null && uri.rawFragment == null) {
                "the origin is a scheme and a host only: $text"
            }
            require(uri.rawPath.isNullOrEmpty() || uri.rawPath == "/") { "the origin has no path: $text" }
            if (cleartext) {
                require(emulatorCleartext && host == EMULATOR_HOST && uri.port != -1) {
                    "the origin must be https: $text"
                }
            }
            val scheme = if (cleartext) "http" else "https"
            return Origin(scheme, host.lowercase(), if (uri.port == -1) defaultPort(scheme) else uri.port)
        }
    }
}
