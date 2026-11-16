package ua.net.svarog.kiosk.core

import java.net.URI

/**
 * The one origin the shell serves (P-144 D3): `https://svarog.net.ua` in a
 * release build and by default in a debug one. Everything else -- a link, a
 * redirect, a frame's navigation -- is refused. Https only, in both builds.
 */
class Origin private constructor(val scheme: String, val host: String, val port: Int) {
    /** «https://host» or «https://host:port», the form `addWebMessageListener` takes. */
    val text: String = if (port == 443) "$scheme://$host" else "$scheme://$host:$port"

    fun owns(url: String?): Boolean {
        if (url == null) return false
        val uri = try {
            URI(url)
        } catch (e: Exception) {
            return false
        }
        if (!uri.scheme.equals("https", ignoreCase = true)) return false
        // A «user@» part has fooled more than one same-origin check; nothing of ours uses one.
        if (uri.rawUserInfo != null) return false
        val host = uri.host ?: return false
        val port = if (uri.port == -1) 443 else uri.port
        return host.equals(this.host, ignoreCase = true) && port == this.port
    }

    /** An absolute https URL on this origin for a path the shell itself chose. */
    fun resolve(path: String): String {
        require(path.startsWith("/") && !path.startsWith("//")) { "path must be origin-relative" }
        return text + path
    }

    override fun toString(): String = text

    companion object {
        fun parse(text: String): Origin {
            val uri = URI(text)
            require(uri.scheme == "https") { "the origin must be https: $text" }
            val host = uri.host
            require(!host.isNullOrEmpty()) { "the origin needs a host: $text" }
            require(uri.rawUserInfo == null && uri.rawQuery == null && uri.rawFragment == null) {
                "the origin is a scheme and a host only: $text"
            }
            require(uri.rawPath.isNullOrEmpty() || uri.rawPath == "/") { "the origin has no path: $text" }
            return Origin("https", host.lowercase(), if (uri.port == -1) 443 else uri.port)
        }
    }
}
