package me.hassandev.phantom.editor.data

import java.time.LocalDate
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.util.Locale
import kotlin.math.abs
import kotlin.math.floor
import kotlin.math.roundToLong

/** Numbers, times and dates as he reads them, the same as in the window on the PC (app/native/src/ui/format.rs). */
object Fmt {
    private val EN = Locale.UK
    /** What the time is, for tests. */
    var now: () -> ZonedDateTime = { ZonedDateTime.now() }

    fun whole(n: Double) = "%,d".format(Locale.US, n.roundToLong())
    fun num(n: Double?) = n?.let(::whole)?.replace('-', '−') ?: "–"
    fun short(n: Double?): String = when {
        n == null -> "–"; abs(n) < 1e4 -> whole(n); abs(n) < 1e5 -> "%.1fK".format(Locale.US, n / 1e3); abs(n) < 1e6 -> "%.0fK".format(Locale.US, n / 1e3); else -> "%.2fM".format(Locale.US, n / 1e6)
    }
    /** For a tile: 98,765 stays, 123,456 becomes 123K. */
    fun big(n: Double?) = when { n == null -> "–"; abs(n) < 1e5 -> num(n); abs(n) < 1e6 -> "${(n / 1e3).roundToLong()}K"; else -> "%.1fM".format(Locale.US, n / 1e6) }
    fun pct(n: Double?) = n?.let { "%.1f%%".format(Locale.US, it) } ?: "–"
    fun size(b: Double?): String = when {
        b == null -> "–"; b >= 1e9 -> "%.1f GB".format(Locale.US, b / 1e9); b >= 1e7 -> "%.0f MB".format(Locale.US, b / 1e6); b >= 1e6 -> "%.1f MB".format(Locale.US, b / 1e6); else -> "${(b / 1e3).roundToLong().coerceAtLeast(1)} KB"
    }
    fun clock(s: Double?, tenths: Boolean = false): String {
        if (s == null || !s.isFinite()) return "–"
        val t = (if (tenths) (s * 10).roundToLong() else floor(s).toLong() * 10).coerceAtLeast(0)
        val (h, m, sec, dec) = listOf(t / 36000, t / 600 % 60, t / 10 % 60, t % 10)
        val end = "%02d".format(sec) + if (dec > 0) ".$dec" else ""
        return if (h > 0) "$h:${"%02d".format(m)}:$end" else "$m:$end"
    }
    /** "2:05", "02:05.5", "1:02:05" or "125" as seconds; null when it isn't a time. */
    fun seconds(text: String): Double? {
        val m = Regex("""(?:(\d+):)?(?:(\d+):)?(\d+)(?:\.(\d+))?""").matchEntire(text.trim()) ?: return null
        val p = listOf(m.groupValues[1], m.groupValues[2], m.groupValues[3]).filter { it.isNotEmpty() }
        if (p.drop(1).any { it.length > 2 || it.toInt() >= 60 }) return null
        return p.fold(0.0) { a, x -> a * 60 + x.toDouble() } + ("0." + m.groupValues[4].ifEmpty { "0" }).toDouble()
    }

    fun date(v: String?): ZonedDateTime? {
        if (v.isNullOrBlank()) return null
        val zone = now().zone; val t = v.replaceFirst(' ', 'T')
        return runCatching { LocalDate.parse(t).atStartOfDay(zone) }.getOrNull() ?: runCatching { OffsetDateTime.parse(t).atZoneSameInstant(zone) }.getOrNull() ?: runCatching { LocalDateTime.parse(t).atZone(zone) }.getOrNull()
    }
    private fun ZonedDateTime.shown(p: String) = format(DateTimeFormatter.ofPattern(p, EN))
    fun longDate() = now().shown("EEEE d MMMM")
    fun dayName(d: ZonedDateTime) = d.shown("EEE d MMM")
    fun day(v: String?): String = date(v)?.let { it.shown(if (it.year == now().year) "d MMM" else "d MMM yyyy") } ?: "–"
    /** "today 22:30", "Fri 22:30" within a week, else "Fri 9 Jan 22:30". */
    fun whenIs(v: String?): String {
        val d = date(v) ?: return "–"
        val name = when (ChronoUnit.DAYS.between(now().toLocalDate(), d.toLocalDate())) { 0L -> "today"; 1L -> "tomorrow"; -1L -> "yesterday"; in 2..6 -> d.shown("EEE"); else -> "${d.shown("EEE")} ${day(v)}" }
        return "$name ${d.shown("HH:mm")}"
    }
    fun ago(v: String?): String {
        val d = date(v) ?: return "–"
        val m = (ChronoUnit.SECONDS.between(d, now()) / 60.0).roundToLong(); val a = abs(m)
        val t = when { a < 1 -> return "just now"; a < 60 -> "$a min"; a < 60 * 36 -> "${(a / 60.0).roundToLong()} h"; a < 1440 * 45 -> "${(a / 1440.0).roundToLong()} days"; else -> return day(v) }
        return if (m > 0) "$t ago" else "in $t"
    }
    /** Minutes a render still needs, never more exact than it is. */
    fun left(minutes: Double?): String = when {
        minutes == null -> ""; minutes < 1 -> "less than a minute left"; else -> minutes.roundToLong().let { if (it < 60) "about $it min left" else "about ${it / 60} h ${it % 60} min left" }
    }
    fun future(v: String?) = date(v)?.isAfter(now()) == true
    fun plural(n: Int, one: String, many: String = one + "s") = "${whole(n.toDouble())} ${if (n == 1) one else many}"
    /** A publish date without a time means 22:30, as in the upload command. */
    fun pubDate(v: String?) = v.orEmpty().let { if (it.length == 10) "${it}T22:30" else it }
    /** With the offset, as the PC writes it. */
    fun iso(d: ZonedDateTime): String = d.format(DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ssxxx"))
    /** The engine writes a time inside a text as {2027-01-03T20:00}; here it becomes one as he reads them. */
    fun times(t: String) = Regex("""\{([^}]*)\}""").replace(t) { whenIs(it.groupValues[1]) }

    /** How a number moved, always with a sign, and whether it clearly fell (by 5% or more). */
    fun change(now: Double?, was: Double?, points: Boolean = false): Pair<String, Boolean>? {
        if (now == null || was == null || !points && was == 0.0) return null
        val d = if (points) now - was else (now - was) / abs(was) * 100
        if (abs(d) < 0.05) return "same" to false
        val n = if (points || abs(d) < 10) "%.1f".format(Locale.US, abs(d)) else "%.0f".format(Locale.US, abs(d))
        return "${if (d > 0) "+" else "−"}$n${if (points) " pts" else "%"}" to (was != 0.0 && (now - was) / abs(was) <= -0.05)
    }
    /** What to say about the next upload: in a few words, and why. */
    fun verdict(n: kotlinx.serialization.json.JsonObject?): Pair<String, String> {
        if (n == null) return "" to "No upload advice yet."
        val slot = n.s("suggested_slot").takeIf { it.isNotEmpty() }?.let(::whenIs)
        return when (n.s("verdict")) {
            "upload_now" -> "Good time to upload" to "The last video has gone quiet." + (slot?.let { " Best slot: $it." } ?: "")
            "wait" -> (slot?.let { "Wait until $it" } ?: "Wait for now") to "The last video is still getting pushed."
            else -> "Can't tell yet" to "The channel numbers are behind."
        }
    }
}
