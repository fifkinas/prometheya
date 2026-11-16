package ua.net.svarog.kiosk.core

/**
 * The smallest JSON the bridge needs, with no library: values are `null`,
 * `Boolean`, `Long`, `Double`, `String`, `List<Any?>` and `Map<String, Any?>`.
 *
 * The page talks to the shell in short messages (`{id, call, args}`), so this is
 * a strict recursive-descent reader with a depth and a length limit -- a page
 * that sends garbage gets a refusal, never a crash of the shell.
 */
object Json {
    const val MAX_LENGTH = 64 * 1024
    private const val MAX_DEPTH = 16

    class ParseError(message: String) : IllegalArgumentException(message)

    fun parse(text: String): Any? {
        if (text.length > MAX_LENGTH) throw ParseError("too long")
        val reader = Reader(text)
        reader.skipSpace()
        val value = reader.value(0)
        reader.skipSpace()
        if (!reader.atEnd()) throw ParseError("trailing text at ${reader.pos}")
        return value
    }

    fun write(value: Any?): String = StringBuilder().also { append(it, value) }.toString()

    private fun append(out: StringBuilder, value: Any?) {
        when (value) {
            null -> out.append("null")
            is Boolean -> out.append(value)
            is Int, is Long, is Short, is Byte -> out.append(value.toString())
            is Double -> appendDouble(out, value)
            is Float -> appendDouble(out, value.toDouble())
            is Number -> out.append(value.toString())
            is String -> appendString(out, value)
            is Map<*, *> -> {
                out.append('{')
                var first = true
                for ((k, v) in value) {
                    if (!first) out.append(',')
                    first = false
                    appendString(out, k.toString())
                    out.append(':')
                    append(out, v)
                }
                out.append('}')
            }
            is Iterable<*> -> {
                out.append('[')
                var first = true
                for (v in value) {
                    if (!first) out.append(',')
                    first = false
                    append(out, v)
                }
                out.append(']')
            }
            else -> appendString(out, value.toString())
        }
    }

    private fun appendDouble(out: StringBuilder, d: Double) {
        if (d.isNaN() || d.isInfinite()) {
            out.append("null")
        } else if (d == Math.rint(d) && kotlin.math.abs(d) < 1e15) {
            out.append(d.toLong())
        } else {
            out.append(d)
        }
    }

    private fun appendString(out: StringBuilder, s: String) {
        out.append('"')
        for (ch in s) {
            when (ch) {
                '"' -> out.append("\\\"")
                '\\' -> out.append("\\\\")
                '\n' -> out.append("\\n")
                '\r' -> out.append("\\r")
                '\t' -> out.append("\\t")
                '\b' -> out.append("\\b")
                '\u000C' -> out.append("\\f")
                // U+2028 and U+2029 end a line inside a script; escaped, they never do.
                ' ' -> out.append("\\u2028")
                ' ' -> out.append("\\u2029")
                else -> if (ch < ' ') out.append(String.format("\\u%04x", ch.code)) else out.append(ch)
            }
        }
        out.append('"')
    }

    private class Reader(val s: String) {
        var pos = 0

        fun atEnd() = pos >= s.length

        fun skipSpace() {
            while (pos < s.length && s[pos] in " \t\r\n") pos++
        }

        fun value(depth: Int): Any? {
            if (depth > MAX_DEPTH) throw ParseError("too deep")
            if (atEnd()) throw ParseError("unexpected end")
            return when (val ch = s[pos]) {
                '{' -> obj(depth)
                '[' -> arr(depth)
                '"' -> str()
                't' -> literal("true", true)
                'f' -> literal("false", false)
                'n' -> literal("null", null)
                else -> if (ch == '-' || ch in '0'..'9') num() else throw ParseError("unexpected '$ch' at $pos")
            }
        }

        private fun literal(word: String, v: Any?): Any? {
            if (!s.startsWith(word, pos)) throw ParseError("bad literal at $pos")
            pos += word.length
            return v
        }

        private fun obj(depth: Int): Map<String, Any?> {
            pos++
            val map = LinkedHashMap<String, Any?>()
            skipSpace()
            if (!atEnd() && s[pos] == '}') {
                pos++
                return map
            }
            while (true) {
                skipSpace()
                if (atEnd() || s[pos] != '"') throw ParseError("key expected at $pos")
                val key = str()
                skipSpace()
                expect(':')
                skipSpace()
                map[key] = value(depth + 1)
                skipSpace()
                if (atEnd()) throw ParseError("unexpected end")
                when (s[pos]) {
                    ',' -> pos++
                    '}' -> {
                        pos++
                        return map
                    }
                    else -> throw ParseError("',' or '}' expected at $pos")
                }
            }
        }

        private fun arr(depth: Int): List<Any?> {
            pos++
            val list = ArrayList<Any?>()
            skipSpace()
            if (!atEnd() && s[pos] == ']') {
                pos++
                return list
            }
            while (true) {
                skipSpace()
                list.add(value(depth + 1))
                skipSpace()
                if (atEnd()) throw ParseError("unexpected end")
                when (s[pos]) {
                    ',' -> pos++
                    ']' -> {
                        pos++
                        return list
                    }
                    else -> throw ParseError("',' or ']' expected at $pos")
                }
            }
        }

        private fun expect(ch: Char) {
            if (atEnd() || s[pos] != ch) throw ParseError("'$ch' expected at $pos")
            pos++
        }

        private fun str(): String {
            pos++
            val out = StringBuilder()
            while (true) {
                if (atEnd()) throw ParseError("unterminated string")
                val ch = s[pos++]
                when {
                    ch == '"' -> return out.toString()
                    ch == '\\' -> {
                        if (atEnd()) throw ParseError("unterminated escape")
                        when (val e = s[pos++]) {
                            '"' -> out.append('"')
                            '\\' -> out.append('\\')
                            '/' -> out.append('/')
                            'b' -> out.append('\b')
                            'f' -> out.append('\u000C')
                            'n' -> out.append('\n')
                            'r' -> out.append('\r')
                            't' -> out.append('\t')
                            'u' -> {
                                if (pos + 4 > s.length) throw ParseError("short \\u escape")
                                val hex = s.substring(pos, pos + 4)
                                val code = hex.toIntOrNull(16) ?: throw ParseError("bad \\u escape")
                                out.append(code.toChar())
                                pos += 4
                            }
                            else -> throw ParseError("bad escape '\\$e'")
                        }
                    }
                    ch < ' ' -> throw ParseError("control character in string")
                    else -> out.append(ch)
                }
            }
        }

        private fun num(): Any {
            val start = pos
            if (s[pos] == '-') pos++
            while (pos < s.length && s[pos] in '0'..'9') pos++
            var fractional = false
            if (pos < s.length && s[pos] == '.') {
                fractional = true
                pos++
                while (pos < s.length && s[pos] in '0'..'9') pos++
            }
            if (pos < s.length && (s[pos] == 'e' || s[pos] == 'E')) {
                fractional = true
                pos++
                if (pos < s.length && (s[pos] == '+' || s[pos] == '-')) pos++
                while (pos < s.length && s[pos] in '0'..'9') pos++
            }
            val text = s.substring(start, pos)
            if (text == "-" || text.isEmpty()) throw ParseError("bad number at $start")
            if (!fractional) text.toLongOrNull()?.let { return it }
            return text.toDoubleOrNull() ?: throw ParseError("bad number at $start")
        }
    }
}

/** Reading helpers over a decoded JSON object; a wrong type reads as absent. */
fun Map<String, Any?>.str(key: String): String? = this[key] as? String

fun Map<String, Any?>.bool(key: String): Boolean? = this[key] as? Boolean

fun Map<String, Any?>.long(key: String): Long? = when (val v = this[key]) {
    is Long -> v
    is Int -> v.toLong()
    is Double -> if (v == Math.rint(v)) v.toLong() else null
    else -> null
}

@Suppress("UNCHECKED_CAST")
fun Map<String, Any?>.obj(key: String): Map<String, Any?>? = this[key] as? Map<String, Any?>

fun Map<String, Any?>.list(key: String): List<Any?>? = this[key] as? List<Any?>
