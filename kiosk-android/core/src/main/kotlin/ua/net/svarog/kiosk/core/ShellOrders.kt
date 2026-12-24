package ua.net.svarog.kiosk.core

import java.io.IOException
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL

/**
 * P-154 D2.2 -- the orders that open, retire or re-key a tablet arrive only by
 * the shell's own request to our server, never through the page.
 *
 * `POST <beat prefix>/tablet-shell`, body `{device_id, ap}`, the kiosk cookie read
 * from the WebView's `CookieManager`. `ap` is the access point ([WifiPlaceKeeper.report],
 * «Т-17a»), null while nothing is known: the second road beside the page's beat,
 * for a tablet whose page is dead.
 * The answer:
 * `{commands: [{id, kind, minutes?}], pin: {salt, hash, iterations} | null,
 * shell: {version_code, sha256, path} | null}` -- bare, or inside the site's
 * usual `{status: "success", data: …}`. A script on the page can make the shell
 * ask, and can even steal an order with the page's cookie (the tablet then stays
 * shut); it cannot mint one, because the shell acts only on what it fetched.
 */
data class ShellCommand(val id: String, val kind: String, val minutes: Long?) {
    companion object {
        /** Door 1 for `minutes` (≤ 10). */
        const val OPEN_TABLET = "open_tablet"

        /** The native card of D2.3: a hand on the tablet holds the button for three seconds. */
        const val RETIRE_KIOSK = "retire_kiosk"

        /** The id goes into the ack's path: nothing but URL-safe characters. */
        val ID = Regex("^[A-Za-z0-9_-]{1,64}$")
        private val KIND = Regex("^[a-z_]{1,32}$")

        fun decode(raw: Any?): ShellCommand? {
            @Suppress("UNCHECKED_CAST")
            val map = raw as? Map<String, Any?> ?: return null
            val id = map.str("id")?.takeIf { ID.matches(it) } ?: return null
            val kind = map.str("kind")?.takeIf { KIND.matches(it) } ?: return null
            return ShellCommand(id, kind, map.long("minutes"))
        }
    }
}

/** One part of the answer: absent (keep the last), `null` (the server has none), or a value. */
sealed class Part<out T> {
    object Keep : Part<Nothing>()

    object Clear : Part<Nothing>()

    data class Put<T>(val value: T) : Part<T>()
}

data class ShellAnswer(
    val commands: List<ShellCommand>,
    val pin: Part<PinRecord>,
    val shell: Part<ShellOffer>,
) {
    companion object {
        /** More than the box ever holds (one command per tablet); the rest is dropped. */
        const val MAX_COMMANDS = 8

        fun decode(text: String): ShellAnswer? {
            val parsed = try {
                Json.parse(text)
            } catch (e: Json.ParseError) {
                return null
            }
            @Suppress("UNCHECKED_CAST")
            val root = parsed as? Map<String, Any?> ?: return null
            val body = if (root["status"] == "success" && root["data"] is Map<*, *>) root.obj("data")!! else root
            val commands = body.list("commands")?.mapNotNull { ShellCommand.decode(it) }?.take(MAX_COMMANDS)
                ?: emptyList()
            return ShellAnswer(
                commands = commands,
                pin = part(body, "pin") { PinRecord.decode(it) },
                shell = part(body, "shell") { ShellOffer.decode(it) },
            )
        }

        /** A malformed part keeps the last one: a bad record must never close a working door. */
        private fun <T> part(body: Map<String, Any?>, key: String, decode: (Map<String, Any?>) -> T?): Part<T> =
            when {
                !body.containsKey(key) -> Part.Keep
                body[key] == null -> Part.Clear
                else -> body.obj(key)?.let(decode)?.let { Part.Put(it) } ?: Part.Keep
            }
    }
}

/**
 * The native client of the orders route and of the ack route. TLS is the
 * platform's own (`network_security.xml`: system trust only, no cleartext); no
 * redirect is followed; an answer is read only if it says JSON and is at most
 * [MAX_BYTES]. A 404 means «no orders» -- the route of wave 2 (brief 3S) is not
 * on the server yet, and a tablet that meets the old server stays quiet.
 *
 * [requireHttps] is false only in the JVM tests, which run a plain local server,
 * and in a debug build pointed at the emulator smoke's stub («Т-14e», `Origin.cleartext`).
 */
class OrdersClient(
    base: String,
    private val requireHttps: Boolean = true,
    private val connectTimeoutMs: Int = 10_000,
    private val readTimeoutMs: Int = 15_000,
) {
    private val base = base.trimEnd('/')

    val ordersUrl: String get() = "$base/tablet-shell"

    fun ackUrl(commandId: String): String {
        require(ShellCommand.ID.matches(commandId)) { "a command id is URL-safe" }
        return "$base/tablet-beat/commands/$commandId/ack"
    }

    sealed class Fetched {
        data class Orders(val answer: ShellAnswer) : Fetched()

        /** 404: no such route yet, or nothing for this tablet -- quietly nothing. */
        object None : Fetched()

        /** The answer was not taken; [reason] is a short English word for one log line. */
        data class Refused(val reason: String) : Fetched()
    }

    sealed class Acked {
        object Taken : Acked()

        /** 404: the server no longer holds the command (expired or answered). */
        object Gone : Acked()

        data class Refused(val reason: String) : Acked()
    }

    fun fetch(deviceId: String, cookie: String?, ap: Map<String, Any?>? = null): Fetched {
        val body = linkedMapOf("device_id" to deviceId, "ap" to ap)
        val response = when (val r = post(ordersUrl, Json.write(body), cookie)) {
            is Outcome.Failed -> return Fetched.Refused(r.reason)
            is Outcome.Answered -> r
        }
        return when {
            response.code in 300..399 -> Fetched.Refused("redirect")
            response.code == 404 -> Fetched.None
            response.code != 200 -> Fetched.Refused("http ${response.code}")
            !isJson(response.contentType) -> Fetched.Refused("content type")
            response.tooLarge -> Fetched.Refused("too large")
            else -> ShellAnswer.decode(String(response.body, Charsets.UTF_8))
                ?.let { Fetched.Orders(it) } ?: Fetched.Refused("malformed")
        }
    }

    fun ack(deviceId: String, commandId: String, status: String, error: String, cookie: String?): Acked {
        require(status in ACK_STATUSES) { "an ack says one of $ACK_STATUSES" }
        val body = Json.write(linkedMapOf("device_id" to deviceId, "status" to status, "error" to error.take(300)))
        val response = when (val r = post(ackUrl(commandId), body, cookie)) {
            is Outcome.Failed -> return Acked.Refused(r.reason)
            is Outcome.Answered -> r
        }
        return when {
            response.code in 200..299 -> Acked.Taken
            response.code == 404 -> Acked.Gone
            response.code in 300..399 -> Acked.Refused("redirect")
            else -> Acked.Refused("http ${response.code}")
        }
    }

    private sealed class Outcome {
        class Answered(val code: Int, val contentType: String?, val body: ByteArray, val tooLarge: Boolean) : Outcome()

        class Failed(val reason: String) : Outcome()
    }

    private fun post(url: String, body: String, cookie: String?): Outcome {
        val target = try {
            URL(url)
        } catch (e: Exception) {
            return Outcome.Failed("bad url")
        }
        if (requireHttps && target.protocol != "https") return Outcome.Failed("not https")
        val conn = try {
            target.openConnection() as HttpURLConnection
        } catch (e: IOException) {
            return Outcome.Failed("network")
        }
        try {
            conn.instanceFollowRedirects = false
            conn.useCaches = false
            conn.connectTimeout = connectTimeoutMs
            conn.readTimeout = readTimeoutMs
            conn.requestMethod = "POST"
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json")
            conn.setRequestProperty("Accept", "application/json")
            if (!cookie.isNullOrEmpty()) conn.setRequestProperty("Cookie", cookie)
            val bytes = body.toByteArray(Charsets.UTF_8)
            conn.setFixedLengthStreamingMode(bytes.size)
            conn.outputStream.use { it.write(bytes) }
            val code = conn.responseCode
            if (code != 200) return Outcome.Answered(code, conn.contentType, ByteArray(0), tooLarge = false)
            if (conn.contentLengthLong > MAX_BYTES) {
                return Outcome.Answered(code, conn.contentType, ByteArray(0), tooLarge = true)
            }
            val read = conn.inputStream.use { readCapped(it) }
            return Outcome.Answered(code, conn.contentType, read ?: ByteArray(0), tooLarge = read == null)
        } catch (e: IOException) {
            return Outcome.Failed("network")
        } finally {
            conn.disconnect()
        }
    }

    companion object {
        const val MAX_BYTES = 64 * 1024

        const val ACK_DONE = "done"
        const val ACK_FAILED = "failed"
        const val ACK_DECLINED = "declined"
        const val ACK_EXPIRED = "expired"
        val ACK_STATUSES = setOf(ACK_DONE, ACK_FAILED, ACK_DECLINED, ACK_EXPIRED)

        fun isJson(contentType: String?): Boolean =
            contentType?.substringBefore(';')?.trim()?.equals("application/json", ignoreCase = true) == true

        /** At most [MAX_BYTES]; null when the stream holds more. */
        fun readCapped(input: InputStream): ByteArray? {
            val out = java.io.ByteArrayOutputStream()
            val buffer = ByteArray(8 * 1024)
            while (true) {
                val n = input.read(buffer)
                if (n < 0) break
                if (out.size() + n > MAX_BYTES) return null
                out.write(buffer, 0, n)
            }
            return out.toByteArray()
        }
    }
}

/**
 * P-154 D2.3 -- «Зняти кіоск» needs a hand on the tablet. The order draws a
 * native card for its ten minutes; the hold button retires only after three
 * seconds held. The ack says `done`, `declined` or `expired`. The clock is the
 * boot clock (`elapsedRealtime`), so a date set back cannot stretch the card.
 */
data class RetireCard(val commandId: String, val shownAtMs: Long) {
    val deadlineMs: Long get() = shownAtMs + LIFE_MS

    fun expired(nowMs: Long): Boolean = nowMs >= deadlineMs || nowMs < shownAtMs

    companion object {
        const val LIFE_MS = 10 * 60_000L
        const val HOLD_MS = 3_000L
    }
}

/** A button that acts only after it has been held down for [holdMs]; letting go earlier does nothing. */
class Hold(val holdMs: Long = RetireCard.HOLD_MS) {
    private var downAtMs = -1L

    val pressed: Boolean get() = downAtMs >= 0

    fun press(nowMs: Long) {
        downAtMs = nowMs
    }

    fun release() {
        downAtMs = -1
    }

    fun complete(nowMs: Long): Boolean = downAtMs >= 0 && nowMs - downAtMs >= holdMs
}

/** The last command ids acted on, so one order never runs twice (a retried answer, a stolen-and-replayed body). */
class SeenCommands(private val keep: Int = 32) {
    private val ids = LinkedHashSet<String>()

    /** True the first time an id is offered; false for any id already seen. */
    fun firstTime(id: String): Boolean {
        if (id in ids) return false
        ids.add(id)
        while (ids.size > keep) ids.remove(ids.first())
        return true
    }
}

/**
 * When a `shell_mark` the shell has not served arrives from the page, it asks --
 * not oftener than once in 20 s (P-154 D2.2). A script can repeat or withhold the
 * mark; the five-minute ask decides then, which is why an order lives ten.
 */
class MarkGate(private val floor: Floor = Floors.MARK_ASK) {
    private var lastMark: String? = null
    private var lastAskMs = 0L

    /** The wait in ms before asking for this mark, or null when the mark needs no ask. */
    fun onMark(mark: String, nowMs: Long): Long? {
        if (mark == lastMark) return null
        lastMark = mark
        return if (floor.allows(lastAskMs, nowMs)) 0 else (lastAskMs + floor.intervalMs - nowMs).coerceIn(0, floor.intervalMs)
    }

    /** Any ask, for any reason, starts the floor again. */
    fun asked(nowMs: Long) {
        lastAskMs = nowMs
    }

    /** The ask did not get through: the same mark is worth asking again. */
    fun failed() {
        lastMark = null
    }
}
