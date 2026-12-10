package ua.net.svarog.kiosk.core

import java.time.DayOfWeek
import java.time.Duration
import java.time.Instant
import java.time.LocalTime
import java.time.ZoneId
import java.time.ZonedDateTime

/** Kyiv. Old tzdata knows only the old spelling, so the shell asks for both. */
val KYIV: ZoneId = try {
    ZoneId.of("Europe/Kyiv")
} catch (e: Exception) {
    ZoneId.of("Europe/Kiev")
}

/**
 * The screen plan the site owns (P-143 D1/D3): the beat's answer carries
 * `screen: {want, until, by_schedule, on_at, off_at, weekdays, server_now}` and
 * the page hands it to the shell through `setScreenPlan`. It is a target, not a
 * command, and the shell keeps the last one so it flips by its own clock with
 * the network down.
 *
 * `weekdays` is a bitmask, bit 0 = Monday ... bit 6 = Sunday (Mon-Sat = 63).
 * `want`/`until` are the server's own answer (an override included) and hold
 * until `until`; past it, or past a plan that never named one, the schedule
 * decides. A plan with `until: null` holds `want` until the next plan.
 */
data class ScreenPlan(
    val want: Boolean,
    val until: Instant?,
    val bySchedule: Boolean,
    val onAt: LocalTime,
    val offAt: LocalTime,
    val weekdays: Int,
    /** server clock minus device clock at the moment the plan arrived. */
    val skew: Duration,
) {
    companion object {
        /** Mon-Sat, 07:00-19:00: the site's own defaults (P-143 D1). */
        val DEFAULT_ON: LocalTime = LocalTime.of(7, 0)
        val DEFAULT_OFF: LocalTime = LocalTime.of(19, 0)

        /** Refuses a plan the shell cannot carry out; null means «keep the old one». */
        fun decode(screen: Map<String, Any?>, receivedAt: Instant): ScreenPlan? {
            val want = when (screen["want"]) {
                "on", true -> true
                "off", false -> false
                else -> return null
            }
            val until = screen.str("until")?.let { parseInstant(it) ?: return null }
            val onAt = screen.str("on_at")?.let { parseTime(it) ?: return null } ?: DEFAULT_ON
            val offAt = screen.str("off_at")?.let { parseTime(it) ?: return null } ?: DEFAULT_OFF
            if (!onAt.isBefore(offAt)) return null
            val weekdays = (screen.long("weekdays") ?: 63L).toInt()
            if (weekdays !in 0..127) return null
            val serverNow = screen.str("server_now")?.let { parseInstant(it) }
            val skew = if (serverNow != null) Duration.between(receivedAt, serverNow) else Duration.ZERO
            return ScreenPlan(
                want = want,
                until = until,
                bySchedule = screen.bool("by_schedule") ?: true,
                onAt = onAt,
                offAt = offAt,
                weekdays = weekdays,
                skew = skew,
            )
        }

        fun parseInstant(text: String): Instant? = try {
            java.time.OffsetDateTime.parse(text).toInstant()
        } catch (e: Exception) {
            try {
                Instant.parse(text)
            } catch (e2: Exception) {
                null
            }
        }

        fun parseTime(text: String): LocalTime? = try {
            LocalTime.parse(if (text.length == 5) "$text:00" else text)
        } catch (e: Exception) {
            null
        }
    }
}

/** What the screen should be now and when that next changes (null: not by the clock). */
data class ScreenTarget(val want: Boolean, val until: Instant?)

object ScreenClock {
    /** A scan or a touch lights a dark tablet for this long (P-143 D5). */
    val LOCAL_WAKE: Duration = Duration.ofMinutes(30)

    /**
     * How long after the shell lit the screen itself -- the plan's «on», or an
     * activity start with `setTurnScreenOn` after a boot or an update -- the
     * system's SCREEN_ON is its echo and not a person («Т-14e»). The same ten
     * seconds as the wake lock that lights it.
     */
    const val OWN_WAKE_MS: Long = 10_000

    /**
     * True when a SCREEN_ON at boot-clock [nowMs] follows the shell's own wake
     * at [ownWakeAtMs] (0: none this boot). Counted as a person, that echo held
     * a dark plan off for [LOCAL_WAKE]: «off» sent within half an hour of «on»
     * was ignored, and a night update or reboot lit the tablet for 30 minutes.
     */
    fun isOwnWake(ownWakeAtMs: Long, nowMs: Long): Boolean =
        ownWakeAtMs > 0 && nowMs >= ownWakeAtMs && nowMs - ownWakeAtMs < OWN_WAKE_MS

    /**
     * The target at device time [deviceNow]. No plan yet (a shell the site has
     * never spoken to) means «on», as Fully's «keep screen on» did.
     */
    fun target(plan: ScreenPlan?, deviceNow: Instant, zone: ZoneId = KYIV): ScreenTarget {
        if (plan == null) return ScreenTarget(true, null)
        val now = deviceNow.plus(plan.skew)
        val held = plan.until
        if (held == null) return ScreenTarget(plan.want, null).toDevice(plan)
        if (now.isBefore(held)) return ScreenTarget(plan.want, held).toDevice(plan)
        return bySchedule(plan, now, zone).toDevice(plan)
    }

    /** The schedule alone, in server time. */
    fun bySchedule(plan: ScreenPlan, now: Instant, zone: ZoneId = KYIV): ScreenTarget {
        if (!plan.bySchedule) return ScreenTarget(true, null)
        if ((plan.weekdays and 0x7F) == 0) return ScreenTarget(false, null)
        val local = now.atZone(zone)
        val today = local.toLocalDate()
        if (isWorkday(plan, today.dayOfWeek)) {
            val on = ZonedDateTime.of(today, plan.onAt, zone).toInstant()
            val off = ZonedDateTime.of(today, plan.offAt, zone).toInstant()
            if (!now.isBefore(on) && now.isBefore(off)) return ScreenTarget(true, off)
            if (now.isBefore(on)) return ScreenTarget(false, on)
        }
        // Dark until the next working day's «on».
        var day = today.plusDays(1)
        repeat(7) {
            if (isWorkday(plan, day.dayOfWeek)) {
                return ScreenTarget(false, ZonedDateTime.of(day, plan.onAt, zone).toInstant())
            }
            day = day.plusDays(1)
        }
        return ScreenTarget(false, null)
    }

    /**
     * The plan with the person at the table on top: a dark target turns «on»
     * for [LOCAL_WAKE] after the last scan or touch, then back to the plan.
     */
    fun effective(target: ScreenTarget, lastActivity: Instant?, deviceNow: Instant): ScreenTarget {
        if (target.want || lastActivity == null) return target
        val wakeEnd = lastActivity.plus(LOCAL_WAKE)
        if (!deviceNow.isBefore(wakeEnd)) return target
        val until = target.until
        // If the plan lights the screen before the wake ends, the wake simply runs into it.
        return ScreenTarget(true, if (until != null && until.isBefore(wakeEnd)) until else wakeEnd)
    }

    private fun isWorkday(plan: ScreenPlan, day: DayOfWeek): Boolean =
        (plan.weekdays and (1 shl (day.value - 1))) != 0

    /** `until` was computed on the server's clock; the alarm is set on the device's. */
    private fun ScreenTarget.toDevice(plan: ScreenPlan): ScreenTarget =
        ScreenTarget(want, until?.minus(plan.skew))
}
