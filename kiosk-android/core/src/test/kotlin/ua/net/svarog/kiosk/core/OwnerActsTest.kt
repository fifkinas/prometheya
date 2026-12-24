package ua.net.svarog.kiosk.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

private class Killed : RuntimeException()

/**
 * A tablet as `DevicePolicyManager` leaves it: what is set stays set over a kill,
 * the oldest persistent preference wins, Android's own memory of HOME (the role)
 * follows the winner a moment later, and a process that loses a granted
 * permission would be ended by Android. [dieAfter] ends the process after that
 * many calls.
 */
private class FakeTablet(private val sdk: Int, val ours: HomeApp, private val others: List<HomeApp>) : OwnerActs {
    val calls = mutableListOf<String>()
    var dieAfter = Int.MAX_VALUE

    var owner = true
    var location = true
    var deviceOpen = false
    val restrictions = Restrictions.always(sdk, release = true).toMutableSet()
    val held = PlaceGrant.PERMISSIONS.toMutableSet()
    val fixed = PlaceGrant.PERMISSIONS.toMutableSet()
    val preferences = mutableListOf(ours.pkg)
    private val goneAtKill = mutableSetOf<String>()
    private var mark = false

    /** Who Android calls HOME with no persistent preference: a package, or null for the chooser. */
    var byItself: String? = ours.pkg

    private fun call(what: String, needsOwner: Boolean = true) {
        if (calls.size >= dieAfter) throw Killed()
        if (needsOwner) assertTrue(owner, "$what after the ownership was given up")
        calls += what
    }

    private fun settleRole() {
        preferences.firstOrNull()?.let { byItself = it }
    }

    fun kill() {
        settleRole()
        held -= goneAtKill
        goneAtKill.clear()
        calls.clear()
        dieAfter = Int.MAX_VALUE
    }

    override fun isOwner() = owner

    override var retiring: Boolean
        get() = mark
        set(value) {
            call("mark $value", needsOwner = false)
            mark = value
        }

    override fun setPermission(permission: String, granted: Boolean): Boolean {
        call("permission $granted")
        if (granted) {
            held += permission
            fixed += permission
        } else {
            fixed -= permission
        }
        return true
    }

    override fun revokeOnKill(permissions: List<String>) {
        call("revoke on kill")
        assertTrue(permissions.none { it in fixed }, "Android keeps a permission the owner still fixes")
        if (sdk >= 33) goneAtKill += permissions
    }

    override fun switchLocation(on: Boolean) {
        call("location $on")
        location = on
    }

    override fun setRestriction(restriction: String, on: Boolean) {
        call("$restriction $on")
        if (on) restrictions += restriction else restrictions -= restriction
    }

    override fun homeApps() = listOf(ours) + others

    override fun currentHome(): String? = preferences.firstOrNull() ?: byItself

    override fun preferHome(app: HomeApp) {
        call("prefer ${app.pkg}")
        preferences += app.pkg
    }

    override fun awaitHomeLeft() {
        call("await the role")
        settleRole()
    }

    override fun forgetHome(pkg: String) {
        call("forget $pkg")
        preferences.removeAll { it == pkg }
    }

    override fun openDevice() {
        call("open the device")
        deviceOpen = true
    }

    override fun giveUpOwnership() {
        call("give up the ownership")
        owner = false
    }
}

/** «Т-17a» and «Т-14f» (P-234 A2, A9, A11): the order of what only the Device Owner may do. */
class OwnerActsTest {
    private val ours = HomeApp("ua.net.svarog.kiosk", "ua.net.svarog.kiosk.KioskActivity", 0, system = false)
    private val launcher = HomeApp("com.sec.android.app.launcher", "com.sec.Launcher", 0, system = true)
    private val fallback = HomeApp("com.android.settings", "com.android.settings.FallbackHome", -1000, system = true)
    private val installed = HomeApp("com.some.launcher", "com.some.Home", 5, system = false)
    private val everybody = listOf(fallback, installed, launcher)

    private fun tablet(sdk: Int = 36, others: List<HomeApp> = everybody) = FakeTablet(sdk, ours, others)

    // -- the grant -----------------------------------------------------------

    @Test
    fun `both location permissions and the switch, from Android 11`() {
        val tablet = tablet()
        assertEquals(emptyList(), PlaceGrant.take(36, tablet))
        assertEquals(listOf("permission true", "permission true", "location true"), tablet.calls)
        for (sdk in 28..29) {
            val old = tablet(sdk)
            assertEquals(emptyList(), PlaceGrant.take(sdk, old))
            assertEquals(emptyList<String>(), old.calls, "nothing below Android 11")
        }
    }

    @Test
    fun `a refused grant is named and the switch is still set`() {
        val tablet = tablet()
        val refusing = object : OwnerActs by tablet {
            override fun setPermission(permission: String, granted: Boolean) = permission != PlaceGrant.FINE
        }
        assertEquals(listOf(PlaceGrant.FINE), PlaceGrant.take(36, refusing))
        assertEquals(listOf("location true"), tablet.calls)
    }

    // -- «Т-14f»: the Home button ----------------------------------------------

    @Test
    fun `the launcher is the system's own, never an installed one nor the boot's stand-in`() {
        assertEquals(launcher, HomeDoor.launcher(listOf(ours) + everybody, ours.pkg))
        assertNull(HomeDoor.launcher(listOf(ours, fallback, installed), ours.pkg))
    }

    @Test
    fun `the retire hands Home to the launcher, whatever Android answers once ours is dropped`() {
        val clearing = tablet().apply { byItself = launcher.pkg }
        HomeDoor.handOver(ours, clearing)
        assertEquals(launcher.pkg, clearing.currentHome())
        assertEquals(emptyList<String>(), clearing.preferences, "dropping ours was enough: nothing is named")
        for (answer in listOf(ours.pkg, null)) {
            val stubborn = tablet().apply { byItself = answer }
            HomeDoor.handOver(ours, stubborn)
            assertEquals(launcher.pkg, stubborn.currentHome(), "Android said $answer")
        }
    }

    @Test
    fun `of two system launchers the one Android leads to stays`() {
        val second = HomeApp("com.sec.android.app.easylauncher", "com.sec.Easy", 0, system = true)
        val tablet = tablet(others = everybody + second).apply { byItself = second.pkg }
        HomeDoor.handOver(ours, tablet)
        assertEquals(second.pkg, tablet.currentHome())
        assertEquals(emptyList<String>(), tablet.preferences)
    }

    @Test
    fun `a tablet with no launcher keeps ours`() {
        val tablet = tablet(others = listOf(fallback))
        HomeDoor.handOver(ours, tablet)
        assertEquals(ours.pkg, tablet.currentHome())
        assertEquals(emptyList<String>(), tablet.calls)
    }

    @Test
    fun `the window opens the location settings, its end shuts them, and Home stays ours`() {
        val tablet = tablet()
        OpenWindow.begin(36, tablet)
        assertFalse(Restrictions.CONFIG_LOCATION in tablet.restrictions)
        assertEquals(ours.pkg, tablet.currentHome())
        tablet.location = false
        OpenWindow.end(36, tablet)
        assertEquals(listOf(ours.pkg), tablet.preferences)
        assertTrue(tablet.calls.none { "prefer" in it || "forget" in it }, "${tablet.calls}")
        assertTrue(Restrictions.CONFIG_LOCATION in tablet.restrictions)
        assertTrue(tablet.location, "somebody switched it off in the window")
    }

    @Test
    fun `a shell killed or a tablet rebooted inside the window has Home as ours all along`() {
        val tablet = tablet()
        OpenWindow.begin(36, tablet)
        tablet.kill()
        assertEquals(ours.pkg, tablet.currentHome(), "what Android starts before the shell has said a word")
        // Started again inside the window: what the start sets leaves the window's exception alone.
        val list = Restrictions.now(36, release = true, windowOpen = true)
        assertEquals(listOf(Restrictions.CONFIG_LOCATION), Restrictions.always(36, true) - list.toSet())
        HomeDoor.takeBack(ours, tablet)
        assertEquals(ours.pkg, tablet.currentHome())
        // Then the alarm, the 30-second guard or a boot closes it.
        OpenWindow.end(36, tablet)
        assertEquals(ours.pkg, tablet.currentHome())
        assertEquals(Restrictions.always(36, true), Restrictions.now(36, release = true, windowOpen = false))
        assertTrue(tablet.restrictions.containsAll(Restrictions.always(36, true)))
    }

    @Test
    fun `below Android 11 the window touches no location`() {
        val tablet = tablet(sdk = 29)
        OpenWindow.begin(29, tablet)
        OpenWindow.end(29, tablet)
        assertTrue(tablet.calls.none { "location" in it }, "${tablet.calls}")
    }

    @Test
    fun `a launcher an old retire left named gives way at the next start`() {
        val tablet = tablet()
        tablet.preferences.add(0, launcher.pkg)
        assertEquals(launcher.pkg, tablet.currentHome())
        HomeDoor.takeBack(ours, tablet)
        assertEquals(ours.pkg, tablet.currentHome())
    }

    // -- «Зняти кіоск» -----------------------------------------------------------

    private fun assertRetired(tablet: FakeTablet, name: String) {
        assertFalse(tablet.owner, name)
        assertFalse(tablet.retiring, name)
        assertFalse(tablet.location, name)
        assertTrue(tablet.deviceOpen, name)
        assertEquals(emptySet<String>(), tablet.restrictions.toSet(), name)
        assertEquals(emptySet<String>(), tablet.fixed.toSet(), name)
        assertEquals(emptyList<String>(), tablet.preferences.toList(), name)
        assertEquals(launcher.pkg, tablet.currentHome(), "$name: Home leads to the launcher")
        tablet.kill()
        assertEquals(emptySet<String>(), tablet.held.toSet(), "$name: the permission once the process has ended")
    }

    @Test
    fun `the mark comes first and goes last, and nothing is denied on the way`() {
        val tablet = tablet()
        Retire.run(36, ours, tablet)
        assertEquals("mark true", tablet.calls.first())
        assertEquals(listOf("give up the ownership", "mark false"), tablet.calls.takeLast(2))
        assertEquals(PlaceGrant.PERMISSIONS.toSet(), tablet.held.toSet(), "held until the process ends: a denial would end it here")
        assertRetired(tablet, "a retire nobody cut short")
    }

    @Test
    fun `a retire killed at any step ends retired at the next start`() {
        val whole = tablet().also { Retire.run(36, ours, it) }.calls.size
        assertTrue(whole > 20)
        for (step in 1 until whole) {
            val tablet = tablet()
            tablet.dieAfter = step
            assertTrue(runCatching { Retire.run(36, ours, tablet) }.exceptionOrNull() is Killed, "step $step")
            tablet.kill()
            assertTrue(Retire.finish(36, ours, tablet), "step $step: the next start applies nothing")
            assertRetired(tablet, "killed after step $step")
        }
    }

    @Test
    fun `a start with no mark finishes nothing`() {
        val tablet = tablet()
        assertFalse(Retire.finish(36, ours, tablet))
        assertEquals(emptyList<String>(), tablet.calls)
        assertTrue(tablet.owner)
    }

    @Test
    fun `an ownership Android keeps leaves the mark for the next start`() {
        val tablet = tablet()
        val refusing = object : OwnerActs by tablet {
            override fun giveUpOwnership() = Unit
        }
        Retire.run(36, ours, refusing)
        assertTrue(tablet.retiring)
        assertTrue(Retire.finish(36, ours, tablet))
        assertRetired(tablet, "the second try")
    }

    @Test
    fun `below Android 13 the permission stays, below 11 location is not touched`() {
        val twelve = tablet(sdk = 32)
        Retire.run(32, ours, twelve)
        twelve.kill()
        assertEquals(PlaceGrant.PERMISSIONS.toSet(), twelve.held.toSet(), "the setup page says so")
        val nine = tablet(sdk = 28)
        Retire.run(28, ours, nine)
        assertTrue(nine.calls.none { "location" in it || "permission" in it || "revoke" in it }, "${nine.calls}")
        assertFalse(nine.owner)
    }
}
