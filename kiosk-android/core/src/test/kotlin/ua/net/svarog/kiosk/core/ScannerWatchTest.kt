package ua.net.svarog.kiosk.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** P-150 D1 on fakes: the «is this a scanner» test and the counters. */
class ScannerWatchTest {
    private val scanner = InputFacts(
        id = 7, name = "SYBLE XB-D30", external = true, virtual = false,
        vendorId = 0x1eab, productId = 0x1a03, keyboardSource = true, alphabetic = true,
    )
    private val builtIn = InputFacts(
        id = 1, name = "gpio-keys", external = false, virtual = false,
        vendorId = 0, productId = 0, keyboardSource = true, alphabetic = false,
    )
    private val virtualKbd = scanner.copy(id = 2, name = "Virtual", external = false, virtual = true)

    @Test
    fun `an external text keyboard is the scanner, the rest are not`() {
        assertTrue(isScanner(scanner, emptySet()))
        assertFalse(isScanner(builtIn, emptySet()))
        assertFalse(isScanner(virtualKbd, emptySet()))
        assertFalse(isScanner(scanner.copy(alphabetic = false), emptySet()))
        assertFalse(isScanner(scanner.copy(keyboardSource = false), emptySet()))
        assertFalse(isScanner(scanner.copy(external = false), emptySet()))
    }

    @Test
    fun `on api 28 a vendor id stands in for isExternal`() {
        assertTrue(isScanner(scanner.copy(external = null), emptySet()))
        assertFalse(isScanner(scanner.copy(external = null, vendorId = 0), emptySet()))
    }

    @Test
    fun `a hub on the ignore list is not the scanner`() {
        assertEquals("1eab:1a03", scanner.pair)
        assertFalse(isScanner(scanner, setOf("1eab:1a03")))
    }

    @Test
    fun `a loss and a return are counted and timed`() {
        val w = ScannerWatch(0, listOf(builtIn, scanner))
        assertTrue(w.peek(0).present)
        assertEquals(ScannerWatch.Change(false, 1_000), w.removed(7, 1_000))
        assertNull(w.removed(7, 1_500), "a second removal is no new loss")
        assertEquals(ScannerWatch.Change(true, 4_000), w.added(scanner, 4_000))
        val r = w.read(10_000)
        assertTrue(r.present)
        assertEquals(1, r.losses)
        assertEquals(3_000L, r.absentMs)
        assertEquals(1_000L, r.lostAtMs)
        assertEquals(4_000L, r.returnedAtMs)
        assertEquals("SYBLE XB-D30 1eab:1a03", r.name)
    }

    @Test
    fun `a read starts the counters again, an absence spans the reads`() {
        val w = ScannerWatch(0, listOf(scanner))
        w.removed(7, 10_000)
        val first = w.read(60_000)
        assertEquals(1, first.losses)
        assertEquals(50_000L, first.absentMs)
        val second = w.read(120_000)
        assertEquals(0, second.losses)
        assertEquals(60_000L, second.absentMs)
        assertFalse(second.present)
        assertEquals("SYBLE XB-D30 1eab:1a03", second.name, "the last scanner seen is still named")
    }

    @Test
    fun `absent at start counts the time but no loss`() {
        val w = ScannerWatch(0, listOf(builtIn))
        val r = w.read(30_000)
        assertFalse(r.present)
        assertEquals(0, r.losses)
        assertEquals(30_000L, r.absentMs)
        assertNull(r.lostAtMs)
    }

    @Test
    fun `ignoring the only keyboard-like device is a loss`() {
        val w = ScannerWatch(0, listOf(scanner))
        assertEquals(ScannerWatch.Change(false, 5), w.setIgnore(setOf("1EAB:1A03"), 5))
    }

    @Test
    fun `two scanners - losing one is not losing the scanner`() {
        val bt = scanner.copy(id = 9, name = "BT scanner", vendorId = 0x05ac, productId = 0x0001)
        val w = ScannerWatch(0, listOf(scanner, bt))
        assertNull(w.removed(7, 100))
        assertEquals(0, w.read(200).losses)
    }
}
