package me.hassandev.phantom.editor.data

/** One thing to say, or a name between them. The same as in the window on the PC (app/native/src/ui/read.rs). */
data class Line(val kind: Kind, val text: String, val lead: String = "", val deep: Int = 0, val near: Boolean = false) {
    enum class Kind { Words, Heading, Point, Marker }
    val said get() = kind == Kind.Words || kind == Kind.Point
    val count get() = text.split(Regex("\\s+")).count { it.isNotEmpty() }
}

object Script {
    private val SHORT = setOf("Dr.", "Mr.", "Mrs.", "Ms.", "vs.", "No.", "St.")
    private val LINK = Regex("""!?\[([^]]*)]\([^)]*\)"""); private val SLANT = Regex("""(^|[\s(“"])[*_]([^*_\s](?:[^*_]*[^*_\s])?)[*_]($|[\s).,!?:;”"])""")
    private val NUMBER = Regex("""^(\d{1,3})[.)]\s+(.*)$"""); private val MARKER = Regex("""^\[[A-Z][A-Z /&,'-]+]$""")

    /** A paragraph in sentences, one thing to say at a time. Very short ones stay with the next. */
    fun sentences(p: String): List<String> {
        val out = mutableListOf<String>(); val s = StringBuilder(); val shut = "\"”’')"; val stop = ".!?…"
        p.forEachIndexed { i, x ->
            s.append(x); val ends = x in stop || x in shut && i > 0 && p[i - 1] in stop
            val n = p.getOrNull(i + 2); val new = p.getOrNull(i + 1) == ' ' && n != null && (n.isUpperCase() || n in '0'..'9' || n in "\"“‘(")
            val t = s.toString().trim(); if (ends && new && t.substringAfterLast(' ') !in SHORT && t.length >= 24) { out += t; s.clear() }
        }
        if (s.isNotBlank()) out += s.toString().trim(); return out
    }

    /** The words without the marks around them: **bold**, _slanted_, `code` and [a link](address). */
    fun plain(t: String): String = SLANT.replace(LINK.replace(t, "$1").replace("**", "").replace("__", "").replace("`", ""), "$1$2$3").trim()

    fun lines(text: String): List<Line> {
        val out = mutableListOf<Line>(); val para = StringBuilder(); var open = false; var before = 0
        fun add(kind: Line.Kind, lead: String, deep: Int, t: String, near: Boolean) {
            val parts = if (kind == Line.Kind.Heading || kind == Line.Kind.Marker) listOf(t) else sentences(t)
            parts.forEachIndexed { i, s -> out += Line(kind, s, if (i == 0) lead else "", deep, near || i > 0) }
        }
        for (l in text.lines() + "") {
            val t = l.trim(); val wide = l.takeWhile { it.isWhitespace() }.sumOf { if (it == '\t') 4.toInt() else 1 }; val bullet = listOf("- ", "* ", "+ ", "• ").firstOrNull { t.startsWith(it) }?.let { t.removePrefix(it) }
            val rule = t.length > 2 && t.all { it in "-*_" }; val number = NUMBER.matchEntire(t); val marker = MARKER.matches(t)
            if ((t.isEmpty() || rule || t.startsWith('#') || bullet != null || number != null || marker) && open) { add(Line.Kind.Words, "", before, plain(para.toString()), false); para.clear(); open = false }
            if (t.isEmpty() || rule || t == "-" || t == "*" || t == "+") continue
            val deep = (wide / 2).coerceAtMost(6)
            when {
                t.startsWith('#') -> plain(t.trimStart('#')).let { if (it.isNotEmpty()) add(Line.Kind.Heading, "", 0, it, false) }
                marker -> add(Line.Kind.Marker, "", 0, t.trim('[', ']'), false)
                bullet != null -> add(Line.Kind.Words, "•", (deep + 1) / 2, plain(bullet.trim().removePrefix("[ ] ").removePrefix("[x] ")), deep > 0)
                number != null -> add(Line.Kind.Point, number.groupValues[1], deep / 2, plain(number.groupValues[2]), false)
                else -> { if (open) para.append(' '); para.append(t); before = if (deep > 0) (deep + 1) / 2 else 0; open = true }
            }
        }
        return out
    }
}
