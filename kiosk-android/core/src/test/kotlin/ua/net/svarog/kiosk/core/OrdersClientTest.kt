package ua.net.svarog.kiosk.core

import com.sun.net.httpserver.HttpExchange
import com.sun.net.httpserver.HttpServer
import java.net.InetSocketAddress
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

/**
 * P-154 D2.2 -- the native orders client against a fake server: a redirect, an
 * oversized answer, a wrong content type, an expired command and a 404, beside
 * the answer it does take. The fake speaks plain http on loopback, so the client
 * is built with `requireHttps = false` here and nowhere else.
 */
class OrdersClientTest {
    private lateinit var server: HttpServer
    private lateinit var base: String
    private val hits = CopyOnWriteArrayList<Hit>()

    data class Hit(val path: String, val method: String, val cookie: String?, val body: String)

    /** What the fake answers on the orders route; replaced per test. */
    @Volatile private var orders: (HttpExchange) -> Unit = { reply(it, 404, "application/json", """{"detail":"Not Found"}""") }

    @Volatile private var ackCode = 200

    @BeforeTest
    fun start() {
        server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.createContext("/api/v1/production/station/") { ex ->
            val body = ex.requestBody.readBytes().toString(Charsets.UTF_8)
            hits.add(Hit(ex.requestURI.path, ex.requestMethod, ex.requestHeaders.getFirst("Cookie"), body))
            when {
                ex.requestURI.path.endsWith("/tablet-shell") -> orders(ex)
                ex.requestURI.path.endsWith("/ack") -> reply(ex, ackCode, "application/json", """{"status":"success","data":null}""")
                else -> reply(ex, 200, "application/json", """{"elsewhere":true}""")
            }
        }
        server.start()
        base = "http://127.0.0.1:${server.address.port}/api/v1/production/station"
    }

    @AfterTest
    fun stop() {
        server.stop(0)
    }

    private fun client() = OrdersClient(base, requireHttps = false, connectTimeoutMs = 5_000, readTimeoutMs = 5_000)

    private fun reply(ex: HttpExchange, code: Int, type: String?, body: String, chunked: Boolean = false) {
        val bytes = body.toByteArray(Charsets.UTF_8)
        if (type != null) ex.responseHeaders.add("Content-Type", type)
        ex.sendResponseHeaders(code, if (chunked) 0 else if (bytes.isEmpty()) -1 else bytes.size.toLong())
        if (bytes.isNotEmpty()) ex.responseBody.use { it.write(bytes) } else ex.close()
    }

    private val pinJson = """{"salt":"${"0a".repeat(16)}","hash":"${"ff".repeat(32)}","iterations":600000}"""
    private val shellJson = """{"version_code":2,"sha256":"${"ab".repeat(32)}","path":"/kiosk/prometheya-kiosk.apk"}"""

    @Test
    fun `an answer is taken with its commands, its pin and its offer, the cookie sent`() {
        orders = {
            reply(
                it, 200, "application/json; charset=utf-8",
                """{"status":"success","data":{"commands":[{"id":"c-1","kind":"open_tablet","minutes":10},""" +
                    """{"id":"c 2","kind":"open_tablet"},{"id":"c3","kind":"retire_kiosk"}],""" +
                    """"pin":$pinJson,"shell":$shellJson}}""",
            )
        }
        val fetched = assertIs<OrdersClient.Fetched.Orders>(client().fetch("d".repeat(32), "kiosk_token=abc"))
        val answer = fetched.answer
        assertEquals(
            listOf(ShellCommand("c-1", "open_tablet", 10), ShellCommand("c3", "retire_kiosk", null)),
            answer.commands,
            "a command whose id is not URL-safe is dropped",
        )
        assertIs<Part.Put<*>>(answer.pin)
        assertEquals(ShellOffer(2, "ab".repeat(32), "/kiosk/prometheya-kiosk.apk"), (answer.shell as Part.Put<*>).value)
        val hit = hits.single()
        assertEquals("/api/v1/production/station/tablet-shell", hit.path)
        assertEquals("POST", hit.method)
        assertEquals("kiosk_token=abc", hit.cookie)
        assertEquals("""{"device_id":"${"d".repeat(32)}","ap":null}""", hit.body, "nothing is known of the access point yet")
    }

    @Test
    fun `the request carries the access point as the page's beat does`() {
        val keeper = WifiPlaceKeeper(sdk = 36)
        keeper.read(interactive = true, resumed = true, nowMs = 1_000) {
            WifiPlace.Raw(joined = true, bssid = "9c:53:22:0a:1b:2c", rssi = -51, freq = 5180)
        }
        client().fetch("d1234567", null, keeper.report(61_000, grant = true, canGrant = true, locOn = true))
        assertEquals(
            """{"device_id":"d1234567","ap":{"state":"ok","via":"read","id":"9c:53:22:0a:1b:2c","rssi":-51,""" +
                """"freq":5180,"age":60,"grant":true,"can_grant":true,"loc_on":true}}""",
            hits.single().body,
        )
    }

    @Test
    fun `null parts clear, absent and malformed parts keep`() {
        orders = { reply(it, 200, "application/json", """{"commands":[],"pin":null,"shell":{"version_code":0}}""") }
        val answer = assertIs<OrdersClient.Fetched.Orders>(client().fetch("d1234567", null)).answer
        assertEquals(Part.Clear, answer.pin)
        assertEquals(Part.Keep, answer.shell)
        assertEquals(null, hits.single().cookie)
        orders = { reply(it, 200, "application/json", """{"commands":[]}""") }
        val bare = assertIs<OrdersClient.Fetched.Orders>(client().fetch("d1234567", null)).answer
        assertEquals(Part.Keep, bare.pin)
        assertEquals(Part.Keep, bare.shell)
    }

    @Test
    fun `a redirect is never followed`() {
        orders = {
            it.responseHeaders.add("Location", "$base/elsewhere")
            reply(it, 302, "application/json", """{"commands":[{"id":"c1","kind":"open_tablet"}]}""")
        }
        assertEquals(OrdersClient.Fetched.Refused("redirect"), client().fetch("d1234567", "k=v"))
        assertEquals(listOf("/api/v1/production/station/tablet-shell"), hits.map { it.path })
    }

    @Test
    fun `an answer past 64 KB is refused, announced or not`() {
        val padding = "x".repeat(OrdersClient.MAX_BYTES)
        val big = """{"commands":[],"pad":"$padding"}"""
        orders = { reply(it, 200, "application/json", big) }
        assertEquals(OrdersClient.Fetched.Refused("too large"), client().fetch("d1234567", null))
        orders = { reply(it, 200, "application/json", big, chunked = true) }
        assertEquals(OrdersClient.Fetched.Refused("too large"), client().fetch("d1234567", null))
        // Exactly at the limit is still read.
        val fits = """{"commands":[],"pad":"${"x".repeat(OrdersClient.MAX_BYTES - 24)}"}"""
        assertEquals(OrdersClient.MAX_BYTES, fits.length)
        orders = { reply(it, 200, "application/json", fits, chunked = true) }
        assertIs<OrdersClient.Fetched.Orders>(client().fetch("d1234567", null))
    }

    @Test
    fun `an answer that is not JSON is refused`() {
        val body = """{"commands":[{"id":"c1","kind":"retire_kiosk"}]}"""
        for (type in listOf("text/html", "text/plain", "application/json-seq", null)) {
            orders = { reply(it, 200, type, body) }
            assertEquals(OrdersClient.Fetched.Refused("content type"), client().fetch("d1234567", null), "$type")
        }
        orders = { reply(it, 200, "application/json", "<html>index</html>") }
        assertEquals(OrdersClient.Fetched.Refused("malformed"), client().fetch("d1234567", null))
    }

    @Test
    fun `a 404 means no orders, quietly`() {
        // Until wave 2 the server has no such route: FastAPI answers 404.
        assertEquals(OrdersClient.Fetched.None, client().fetch("d1234567", "k=v"))
        orders = { reply(it, 403, "application/json", """{"detail":"x"}""") }
        assertEquals(OrdersClient.Fetched.Refused("http 403"), client().fetch("d1234567", null))
    }

    @Test
    fun `an expired retire card acks expired, and a command the server dropped is gone`() {
        orders = { reply(it, 200, "application/json", """{"commands":[{"id":"r-9","kind":"retire_kiosk"}]}""") }
        val command = assertIs<OrdersClient.Fetched.Orders>(client().fetch("d1234567", "k=v")).answer.commands.single()
        assertEquals(ShellCommand.RETIRE_KIOSK, command.kind)
        val card = RetireCard(command.id, shownAtMs = 1_000)
        val now = 1_000 + RetireCard.LIFE_MS
        assertTrue(card.expired(now))
        assertEquals(OrdersClient.Acked.Taken, client().ack("d1234567", card.commandId, OrdersClient.ACK_EXPIRED, "", "k=v"))
        val ack = hits.last()
        assertEquals("/api/v1/production/station/tablet-beat/commands/r-9/ack", ack.path)
        assertEquals("""{"device_id":"d1234567","status":"expired","error":""}""", ack.body)
        assertEquals("k=v", ack.cookie)
        // The server's box expired it first: its ack route says 404, and that is the end of it.
        ackCode = 404
        assertEquals(OrdersClient.Acked.Gone, client().ack("d1234567", "r-9", OrdersClient.ACK_DONE, "", null))
    }

    @Test
    fun `nothing but https leaves a real client, and a bad id never reaches a path`() {
        val real = OrdersClient(base)
        assertEquals(OrdersClient.Fetched.Refused("not https"), real.fetch("d1234567", null))
        assertTrue(hits.isEmpty())
        assertEquals(
            true,
            runCatching { client().ackUrl("../../auth/check") }.isFailure,
        )
        assertEquals(true, runCatching { client().ack("d1234567", "c1", "unlocked", "", null) }.isFailure)
    }
}
