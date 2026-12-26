package ua.net.svarog.kiosk.core

import javax.crypto.SecretKeyFactory
import javax.crypto.spec.PBEKeySpec
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull

class PinDoorTest {
    private val salt = ByteArray(16) { it.toByte() }

    private fun hex(b: ByteArray) = b.joinToString("") { "%02x".format(it) }

    /** What the site does in Python: `hashlib.pbkdf2_hmac('sha256', pin, salt, n)`. */
    private fun record(pin: String, iterations: Int = PinRecord.MIN_ITERATIONS): PinRecord {
        val spec = PBEKeySpec(pin.toCharArray(), salt, iterations, 256)
        val hash = SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256").generateSecret(spec).encoded
        val decoded = PinRecord.decode(mapOf("salt" to hex(salt), "hash" to hex(hash), "iterations" to iterations.toLong()))
        return assertNotNull(decoded)
    }

    @Test
    fun `a known pbkdf2 vector matches python's hashlib`() {
        // hashlib.pbkdf2_hmac('sha256', b'password', b'salt', 1, 32).hex() -- RFC 7914 / common test vector.
        val spec = PBEKeySpec("password".toCharArray(), "salt".toByteArray(), 1, 256)
        val out = SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256").generateSecret(spec).encoded
        assertEquals("120fb6cffcf8b32c43e7225256c4f837a86548c92ccc35480805987cb70be17b", hex(out))
    }

    @Test
    fun `the right pin opens and clears the count`() {
        val r = record("482913")
        val (a, s) = PinDoor.attempt("482913", r, PinDoorState(failures = 3), 0)
        assertIs<PinAttempt.Open>(a)
        assertEquals(PinDoorState(), s)
    }

    @Test
    fun `five wrong tries lock for five minutes, then ten`() {
        val r = record("482913")
        var state = PinDoorState()
        var now = 1_000_000L
        for (left in 4 downTo 1) {
            val (a, s) = PinDoor.attempt("000000", r, state, now)
            assertEquals(PinAttempt.Wrong(left), a)
            state = s
        }
        val (locked, s5) = PinDoor.attempt("000000", r, state, now)
        assertEquals(PinAttempt.Locked(now + 5 * 60_000), locked)
        state = s5
        // Even the right PIN waits out the lock.
        assertEquals(PinAttempt.Locked(now + 5 * 60_000), PinDoor.attempt("482913", r, state, now + 60_000).first)
        now += 5 * 60_000
        repeat(4) { state = PinDoor.attempt("111111", r, state, now).second }
        val (again, _) = PinDoor.attempt("111111", r, state, now)
        assertEquals(PinAttempt.Locked(now + 10 * 60_000), again)
    }

    @Test
    fun `an empty pin is no try, and a lock still says so`() {
        val r = record("482913")
        val four = PinDoorState(failures = 4, level = 1)
        assertEquals(PinAttempt.Empty to four, PinDoor.attempt("", r, four, 0))
        val shut = PinDoorState(level = 1, lockedUntilMs = 300_000)
        assertEquals(PinAttempt.Locked(300_000) to shut, PinDoor.attempt("", r, shut, 0))
        assertEquals(PinAttempt.NoPin to four, PinDoor.attempt("", null, four, 0))
    }

    @Test
    fun `typing keeps a box open, but not for ever`() {
        assertEquals(60_000, PinDoor.boxTimeMs(PinDoor.IDLE_MS, 0))
        assertEquals(60_000, PinDoor.boxTimeMs(PinDoor.IDLE_MS, 120_000))
        assertEquals(20_000, PinDoor.boxTimeMs(PinDoor.IDLE_MS, 280_000))
        assertEquals(120_000, PinDoor.boxTimeMs(WifiCard.IDLE_MS, 180_000))
        assertEquals(0, PinDoor.boxTimeMs(WifiCard.IDLE_MS, 900_000))
    }

    @Test
    fun `the wait stops doubling at its ceiling`() {
        assertEquals(PinDoor.lockMs(11), PinDoor.lockMs(20))
        assertEquals(5 * 60_000L * 1024, PinDoor.lockMs(11))
    }

    @Test
    fun `no pin from the site means the door cannot open`() {
        assertIs<PinAttempt.NoPin>(PinDoor.attempt("1234", null, PinDoorState(), 0).first)
    }

    @Test
    fun `a weak or malformed record is refused`() {
        assertNull(PinRecord.decode(mapOf("salt" to hex(salt), "hash" to "00".repeat(32), "iterations" to 1L)))
        // The floor is 600 000: the old 10 000 let a leaked 6-digit hash fall in about a second.
        assertNull(PinRecord.decode(mapOf("salt" to hex(salt), "hash" to "00".repeat(32), "iterations" to 599_999L)))
        assertNull(PinRecord.decode(mapOf("salt" to hex(salt), "hash" to "00".repeat(32), "iterations" to 10_000L)))
        assertNotNull(PinRecord.decode(mapOf("salt" to hex(salt), "hash" to "00".repeat(32), "iterations" to 600_000L)))
        assertNull(PinRecord.decode(mapOf("salt" to "abc", "hash" to "00".repeat(32), "iterations" to 600_000L)))
        assertNull(PinRecord.decode(mapOf("salt" to hex(salt), "hash" to "ZZ".repeat(32), "iterations" to 600_000L)))
        assertNull(PinRecord.decode(mapOf("salt" to "00".repeat(8), "hash" to "00".repeat(32), "iterations" to 600_000L)))
    }
}
