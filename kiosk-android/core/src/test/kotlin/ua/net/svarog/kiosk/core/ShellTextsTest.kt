package ua.net.svarog.kiosk.core

import java.io.File
import javax.xml.parsers.DocumentBuilderFactory
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * The Wi-Fi card (P-154 D1.1) and the retire card (D2.3) say exactly what the
 * plan wrote. The resources live in the app module; this reads them as text, so
 * a word changed by hand fails here and not on a tablet.
 */
class ShellTextsTest {
    private val strings: Map<String, String> by lazy {
        val file = generateSequence(File("").absoluteFile) { it.parentFile }
            .map { File(it, "app/src/main/res/values/strings.xml") }
            .first { it.isFile }
        val doc = DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(file)
        val nodes = doc.getElementsByTagName("string")
        (0 until nodes.length).associate { i ->
            val node = nodes.item(i)
            node.attributes.getNamedItem("name").nodeValue to
                node.textContent.replace("\\'", "'").replace("\\\"", "\"")
                    .replace("%1\$s", "{назва}").replace("%1\$d", "{код}")
        }
    }

    @Test
    fun `the wifi card says the plan's words`() {
        val expected = mapOf(
            "wifi_title" to "Wi-Fi цього планшета",
            "wifi_ssid" to "Назва мережі",
            "wifi_password" to "Пароль мережі",
            "wifi_show" to "Показати пароль",
            "wifi_hidden" to "Мережа прихована",
            "wifi_connect" to "Підключити",
            "wifi_close" to "Закрити",
            "wifi_connecting" to "Підключаюсь до «{назва}»…",
            "wifi_timed_out" to "Не вдалося підключитися до «{назва}» за 30 секунд. Перевірте назву й пароль.",
            "wifi_rejected" to "Планшет не прийняв цю мережу (код {код}). Покличте програміста.",
        )
        for ((name, text) in expected) assertEquals(text, strings[name], name)
    }

    @Test
    fun `the retire card says the plan's words`() {
        val expected = mapOf(
            "retire_title" to "Зняти кіоск із цього планшета?",
            "retire_body" to "Після цього планшет стане звичайним Android і перестане бути столом. " +
                "Повернути кіоск можна лише скиданням планшета.",
            "retire_hold" to "Тримайте 3 секунди, щоб зняти кіоск",
            "retire_keep" to "Не знімати",
        )
        for ((name, text) in expected) assertEquals(text, strings[name], name)
    }

    @Test
    fun `no tablet text promises Android's Settings any more`() {
        assertTrue(strings.isNotEmpty())
        assertFalse(strings.values.any { "10 хвилин" in it }, "the PIN no longer opens a ten-minute Settings window")
    }
}
