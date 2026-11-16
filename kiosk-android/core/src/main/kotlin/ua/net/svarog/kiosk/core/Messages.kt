package ua.net.svarog.kiosk.core

/**
 * The bridge's wire (P-144 D4): the page posts `{id, call, args}` and the shell
 * answers `{id, ok: true, value}` or `{id, ok: false, error}`. The shell may also
 * push `{event, ...}` on its own (P-150 D2: `{event: 'scanner', present, at}`).
 *
 * The id is the page's and is echoed back untouched (a string or a number);
 * anything else in its place is refused. A call the shell does not know is
 * refused with `unknown_call`, never ignored -- a page that waits for an answer
 * must always get one.
 */
object Messages {
    /** Every call the shell answers. The page's own contract: docs/stations.md. */
    val CALLS: Set<String> = setOf(
        "hello",
        "info",
        "reload",
        "reboot",
        "setScreenPlan",
        "alive",
        "unlock",
        "retire",
        "usbPulse",
    )

    /** Error words the page may switch on; anything else is a detail for a log. */
    const val E_MALFORMED = "malformed"
    const val E_UNKNOWN_CALL = "unknown_call"
    const val E_BAD_ARGS = "bad_args"
    const val E_NOT_OWNER = "not_device_owner"
    const val E_UNSUPPORTED = "unsupported"
    const val E_FAILED = "failed"

    data class Request(val id: Any, val call: String, val args: Map<String, Any?>)

    sealed class Decoded {
        data class Ok(val request: Request) : Decoded()

        /** Refused before dispatch; [reply] is the answer to post back. */
        data class Refused(val reply: String) : Decoded()
    }

    fun decode(text: String): Decoded {
        val root = try {
            Json.parse(text)
        } catch (e: Json.ParseError) {
            return Decoded.Refused(error(null, E_MALFORMED))
        }
        @Suppress("UNCHECKED_CAST")
        val map = root as? Map<String, Any?> ?: return Decoded.Refused(error(null, E_MALFORMED))
        val id = map["id"]
        val validId = when (id) {
            is String -> id.length in 1..64
            is Long -> true
            else -> false
        }
        if (!validId) return Decoded.Refused(error(null, E_MALFORMED))
        val call = map["call"] as? String ?: return Decoded.Refused(error(id, E_MALFORMED))
        if (call !in CALLS) return Decoded.Refused(error(id, E_UNKNOWN_CALL))
        val args = when (val a = map["args"]) {
            null -> emptyMap()
            is Map<*, *> -> {
                @Suppress("UNCHECKED_CAST")
                a as Map<String, Any?>
            }
            else -> return Decoded.Refused(error(id, E_BAD_ARGS))
        }
        return Decoded.Ok(Request(id!!, call, args))
    }

    fun ok(id: Any?, value: Any? = null): String =
        Json.write(linkedMapOf("id" to id, "ok" to true, "value" to value))

    fun error(id: Any?, error: String): String =
        Json.write(linkedMapOf("id" to id, "ok" to false, "error" to error))

    fun event(name: String, fields: Map<String, Any?>): String =
        Json.write(LinkedHashMap<String, Any?>().apply {
            put("event", name)
            putAll(fields)
        })
}
