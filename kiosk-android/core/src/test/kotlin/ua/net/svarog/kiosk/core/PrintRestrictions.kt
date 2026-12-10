package ua.net.svarog.kiosk.core

/**
 * «Т-14e»: prints [Restrictions.always] for one SDK and build, a line each, so the
 * emulator smoke checks the device against the shell's own list and never a copy:
 *
 *     gradle -q :core:printRestrictions -Psdk=34 -Prelease=false
 *
 * It lives beside the tests, not in the shell: nothing on a tablet runs it.
 */
fun main(args: Array<String>) {
    val sdk = requireNotNull(args.getOrNull(0)?.toIntOrNull()) { "usage: printRestrictions <sdk> <release: true|false>" }
    val release = when (args.getOrNull(1)) {
        "true" -> true
        "false" -> false
        else -> throw IllegalArgumentException("usage: printRestrictions <sdk> <release: true|false>")
    }
    Restrictions.always(sdk, release).forEach(::println)
}
