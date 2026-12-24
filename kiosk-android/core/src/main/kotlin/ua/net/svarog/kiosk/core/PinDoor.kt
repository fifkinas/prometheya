package ua.net.svarog.kiosk.core

import java.security.MessageDigest
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.PBEKeySpec

/**
 * The service PIN's record (P-144 D9, P-154 D5): never the PIN itself, a salted
 * hash -- PBKDF2-HMAC-SHA256, `{salt, hash, iterations}` in lowercase hex. The
 * site makes it in Python with `hashlib.pbkdf2_hmac('sha256', pin, salt, n)`.
 * Since P-154 D2.2 it reaches the shell only in the answer to the shell's own
 * request, never through the page.
 */
data class PinRecord(val salt: ByteArray, val hash: ByteArray, val iterations: Int) {
    companion object {
        /** ≈ 1–2 s a try on the T618 (to be measured at the bench): a leaked hash of a long PIN stays costly offline. */
        const val MIN_ITERATIONS = 600_000
        const val MAX_ITERATIONS = 2_000_000

        fun decode(pin: Map<String, Any?>): PinRecord? {
            val salt = hex(pin.str("salt")) ?: return null
            val hash = hex(pin.str("hash")) ?: return null
            val iterations = pin.long("iterations")?.toInt() ?: return null
            if (salt.size < 16 || hash.size != 32) return null
            if (iterations !in MIN_ITERATIONS..MAX_ITERATIONS) return null
            return PinRecord(salt, hash, iterations)
        }

        fun hex(text: String?): ByteArray? {
            if (text == null || text.length % 2 != 0 || text.length > 256) return null
            if (!text.all { it in '0'..'9' || it in 'a'..'f' }) return null
            return ByteArray(text.length / 2) { i -> text.substring(i * 2, i * 2 + 2).toInt(16).toByte() }
        }
    }

    /** The form the shell keeps, decoded again by [decode]. */
    fun encode(): Map<String, Any?> = linkedMapOf(
        "salt" to toHex(salt),
        "hash" to toHex(hash),
        "iterations" to iterations.toLong(),
    )

    private fun toHex(bytes: ByteArray): String = bytes.joinToString("") { "%02x".format(it) }

    fun matches(pin: String): Boolean {
        val spec = PBEKeySpec(pin.toCharArray(), salt, iterations, hash.size * 8)
        val derived = try {
            SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256").generateSecret(spec).encoded
        } finally {
            spec.clearPassword()
        }
        return MessageDigest.isEqual(derived, hash)
    }

    override fun equals(other: Any?): Boolean =
        other is PinRecord && salt.contentEquals(other.salt) && hash.contentEquals(other.hash) &&
            iterations == other.iterations

    override fun hashCode(): Int = hash.contentHashCode()
}

/**
 * The offline door's lock: five wrong tries close it for five minutes, and every
 * next five double the wait (P-144 D9). Kept by the shell across restarts, so
 * pulling the plug does not reset the count. An empty field is no try.
 */
data class PinDoorState(val failures: Int = 0, val level: Int = 0, val lockedUntilMs: Long = 0)

sealed class PinAttempt {
    object Open : PinAttempt()

    data class Wrong(val triesLeft: Int) : PinAttempt()

    data class Locked(val untilMs: Long) : PinAttempt()

    /** Nothing was typed: refused, not counted. */
    object Empty : PinAttempt()

    /** The site has not set a PIN yet: the door cannot open at all. */
    object NoPin : PinAttempt()
}

object PinDoor {
    const val TRIES = 5
    const val FIRST_LOCK_MS = 5 * 60_000L

    /** The box closes by itself after so long without a touch: a scan typed into it is a scan lost. */
    const val IDLE_MS = 60_000L

    /** What is typed holds a box open no longer than this after the last finger on it ([boxTimeMs]). */
    const val TYPING_MS = 5 * 60_000L

    /**
     * How long a box stays open from now: its whole [idleMs] after a finger or a key of
     * the touch keyboard. That keyboard is a window of its own, so its text is the only
     * sign of the hand on it; but a keyboard app may hand a scanner's digits on as its own
     * text, so text alone cannot hold the box for ever.
     */
    fun boxTimeMs(idleMs: Long, sinceFingerMs: Long): Long = minOf(idleMs, TYPING_MS - sinceFingerMs).coerceAtLeast(0)

    /** 5 min doubled ten times is three and a half days; no wait grows past it. */
    private const val MAX_LEVEL = 10

    fun lockMs(level: Int): Long = FIRST_LOCK_MS shl (level - 1).coerceIn(0, MAX_LEVEL)

    fun attempt(
        pin: String,
        record: PinRecord?,
        state: PinDoorState,
        nowMs: Long,
    ): Pair<PinAttempt, PinDoorState> {
        if (record == null) return PinAttempt.NoPin to state
        if (nowMs < state.lockedUntilMs) return PinAttempt.Locked(state.lockedUntilMs) to state
        if (pin.isEmpty()) return PinAttempt.Empty to state
        if (pin.length <= 32 && record.matches(pin)) {
            return PinAttempt.Open to PinDoorState()
        }
        val failures = state.failures + 1
        if (failures < TRIES) {
            return PinAttempt.Wrong(TRIES - failures) to state.copy(failures = failures)
        }
        val level = (state.level + 1).coerceAtMost(MAX_LEVEL + 1)
        val until = nowMs + lockMs(level)
        return PinAttempt.Locked(until) to PinDoorState(failures = 0, level = level, lockedUntilMs = until)
    }
}
