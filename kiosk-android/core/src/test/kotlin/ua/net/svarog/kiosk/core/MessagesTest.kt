package ua.net.svarog.kiosk.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertIs

class MessagesTest {
    @Test
    fun `a known call decodes with its args`() {
        val d = Messages.decode("""{"id":"a1","call":"setScreenPlan","args":{"usb":{"ignore":[]}}}""")
        val ok = assertIs<Messages.Decoded.Ok>(d)
        assertEquals("a1", ok.request.id)
        assertEquals("setScreenPlan", ok.request.call)
        assertEquals(mapOf("ignore" to emptyList<Any?>()), ok.request.args["usb"])
    }

    @Test
    fun `unlock and retire left the codec and are refused like any unknown call`() {
        // P-154 D2.1: nothing a page can say opens, retires or re-keys the tablet.
        for (call in listOf("unlock", "retire", "open_tablet", "retire_kiosk", "setPin")) {
            val r = assertIs<Messages.Decoded.Refused>(
                Messages.decode("""{"id":"x","call":"$call","args":{"minutes":10,"confirm":true}}"""),
                call,
            )
            assertEquals("""{"id":"x","ok":false,"error":"unknown_call"}""", r.reply, call)
        }
        assertEquals(
            setOf("hello", "info", "reload", "reboot", "setScreenPlan", "alive", "usbPulse"),
            Messages.CALLS,
        )
    }

    @Test
    fun `a numeric id is echoed as a number`() {
        val ok = assertIs<Messages.Decoded.Ok>(Messages.decode("""{"id":7,"call":"info"}"""))
        assertEquals("""{"id":7,"ok":true,"value":{"a":1}}""", Messages.ok(ok.request.id, mapOf("a" to 1)))
    }

    @Test
    fun `an unknown call is refused, never ignored`() {
        val r = assertIs<Messages.Decoded.Refused>(Messages.decode("""{"id":"x","call":"exec","args":{}}"""))
        assertEquals("""{"id":"x","ok":false,"error":"unknown_call"}""", r.reply)
    }

    @Test
    fun `garbage gets a malformed answer with no id`() {
        for (text in listOf("", "nope", "[1,2]", """{"call":"info"}""", """{"id":{},"call":"info"}""", """{"id":"1"}""")) {
            val r = assertIs<Messages.Decoded.Refused>(Messages.decode(text), text)
            assertEquals(true, r.reply.contains("\"malformed\""), text)
        }
    }

    @Test
    fun `args that are not an object are refused`() {
        val r = assertIs<Messages.Decoded.Refused>(Messages.decode("""{"id":"1","call":"info","args":[1]}"""))
        assertEquals("""{"id":"1","ok":false,"error":"bad_args"}""", r.reply)
    }

    @Test
    fun `an event carries its name first`() {
        assertEquals(
            """{"event":"scanner","present":false,"at":"2026-11-16T10:00:00Z"}""",
            Messages.event("scanner", linkedMapOf("present" to false, "at" to "2026-11-16T10:00:00Z")),
        )
    }

    @Test
    fun `json round trips strings that would break a script`() {
        val text = "Немає зв'язку \"x\" \\ \n   \u0001"
        val back = Json.parse(Json.write(mapOf("t" to text))) as Map<*, *>
        assertEquals(text, back["t"])
        assertEquals(false, Json.write(text).contains(' '))
    }

    @Test
    fun `json reads numbers, nesting and literals`() {
        val v = Json.parse(""" {"a":[1,-2.5,1e3,true,false,null],"b":{"c":"A"}} """) as Map<*, *>
        assertEquals(listOf(1L, -2.5, 1000.0, true, false, null), v["a"])
        assertEquals(mapOf("c" to "A"), v["b"])
    }

    @Test
    fun `json refuses trailing text, deep nesting and huge input`() {
        assertFailsWith<Json.ParseError> { Json.parse("{} x") }
        assertFailsWith<Json.ParseError> { Json.parse("[".repeat(40) + "]".repeat(40)) }
        assertFailsWith<Json.ParseError> { Json.parse("\"" + "a".repeat(Json.MAX_LENGTH) + "\"") }
        assertFailsWith<Json.ParseError> { Json.parse("{\"a\":}") }
    }
}
