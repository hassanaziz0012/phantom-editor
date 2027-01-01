package me.hassandev.phantom.editor.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.awaitHorizontalTouchSlopOrCancellation
import androidx.compose.foundation.gestures.horizontalDrag
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlin.math.floor
import kotlin.math.log10
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.JsonPrimitive
import me.hassandev.phantom.editor.R
import me.hassandev.phantom.editor.data.Channel
import me.hassandev.phantom.editor.data.Fmt
import me.hassandev.phantom.editor.data.Store
import me.hassandev.phantom.editor.data.VideoStat
import me.hassandev.phantom.editor.data.a
import me.hassandev.phantom.editor.data.b
import me.hassandev.phantom.editor.data.f
import me.hassandev.phantom.editor.data.o
import me.hassandev.phantom.editor.data.s

private val METRICS = listOf("views" to "Views", "impressions" to "Times shown", "ctr" to "Click rate", "subscribers" to "Subscribers")
private val SORTS = listOf("published" to "Newest", "views" to "Views", "ctr" to "Click rate", "impressions" to "Times shown", "watched" to "Watched", "likes" to "Likes", "comments" to "Comments")
private fun say(k: String, n: Double?) = when (k) { "ctr" -> Fmt.pct(n); "subscribers" -> (if ((n ?: 0.0) > 0) "+" else "") + Fmt.num(n); else -> Fmt.num(n) }

@Composable
fun ChannelPage() {
    val store = store; val nav = LocalNav.current; val context = LocalContext.current; val data by store.channel.live(); var k by rememberSaveable { mutableStateOf("views") }; var sort by rememberSaveable { mutableStateOf("published") }; var menu by remember { mutableStateOf(false) }
    Page("Channel", "Last 28 days" + (data?.at?.takeIf { it.isNotEmpty() }?.let { ", updated ${Fmt.ago(it)}" } ?: ""), big = true, actions = { MainActions() }) { end ->
        val d = data ?: return@Page Missing(store.channel); val c = MaterialTheme.colorScheme; val h = LocalHue.current
        Pull({ store.refresh("channel", "Getting new numbers") }) {
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 4.dp, bottom = end)) {
                d.error?.takeIf { it.isNotEmpty() }?.let { item { Card(Modifier.padding(bottom = 12.dp), color = c.errorContainer, on = c.onErrorContainer) { Text(it, style = MaterialTheme.typography.bodyMedium) } } }
                item("numbers") {
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) { METRICS.chunked(2).forEach { row -> Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) { row.forEach { (key, label) ->
                        val m = Fmt.change(d.totals.f(key), d.previous.f(key), key == "ctr"); val on = key == k
                        val (bg, fg) = when { on -> h.stat to h.onStat; m?.second == true -> c.errorContainer to c.onErrorContainer; else -> c.secondaryContainer to c.onSecondaryContainer }
                        Tile(label, if (key == "ctr") Fmt.pct(d.totals.f(key)) else (if (key == "subscribers" && (d.totals.f(key) ?: 0.0) > 0) "+" else "") + Fmt.big(d.totals.f(key)), m?.first.orEmpty(), Modifier.weight(1f).semantics { contentDescription = "$label, ${say(key, d.totals.f(key))}" }, bg, fg) { k = key }
                    } } } }
                }
                if (d.daily.isNotEmpty()) item("chart") { Card(Modifier.padding(top = 8.dp), RoundedCornerShape(28.dp), pad = PaddingValues(start = 8.dp, end = 12.dp, top = 14.dp, bottom = 10.dp)) { Chart(d, k) } }
                item("watch") {
                    Row(Modifier.padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        @Composable fun small(t: String, v: String, key: String) = Card(Modifier.weight(1f)) { Dim(t, style = MaterialTheme.typography.labelLarge); Text(v, style = MaterialTheme.typography.headlineSmallEmphasized); val m = Fmt.change(d.totals.f(key), d.previous.f(key)); Text(m?.first ?: " ", color = if (m?.second == true) c.error else c.tertiary, style = MaterialTheme.typography.labelMedium) }
                        small("Watch time", d.totals.f("watch_time_hours")?.let { "${Fmt.whole(it)} h" } ?: "–", "watch_time_hours"); small("Average watch", Fmt.clock(d.totals.f("avg_view_duration_ms")?.div(1000)), "avg_view_duration_ms")
                    }
                }
                item("next") { NextFacts(d) }
                item("commenthead") { Head("Comments to answer", count = d.comments.size.takeIf { it > 0 }); if (d.comments.isEmpty()) Dim(if (d.at.isNullOrEmpty()) "Not loaded yet." else "You've answered everyone.", Modifier.padding(horizontal = 4.dp)) }
                itemsIndexed(d.comments, key = { i, x -> "c$i${x.id}" }) { i, x ->
                    Card(Modifier.padding(bottom = 3.dp), part(i, d.comments.size), onClick = { openUrl(context, x.url) }) {
                        Text(x.text, style = MaterialTheme.typography.bodyLarge, maxLines = 5, overflow = TextOverflow.Ellipsis)
                        Dim("${x.author} on ${x.video}, ${if (Fmt.date(x.published) != null) Fmt.ago(x.published) else x.published}", Modifier.padding(top = 4.dp), MaterialTheme.typography.bodySmall, 2)
                    }
                }
                item("videohead") {
                    Head("Videos", count = d.videos.size) { Box { Btn(SORTS.first { it.first == sort }.second, kind = Kind.Quiet, icon = R.drawable.i_sort) { menu = true }; DropdownMenu(menu, { menu = false }, shape = RoundedCornerShape(16.dp)) { SORTS.forEach { (key, t) -> DropdownMenuItem({ Text(t) }, { sort = key; menu = false }, trailingIcon = if (key == sort) ({ Ic(R.drawable.i_check) }) else null) } } } }
                }
                val l = when (sort) { "published" -> d.videos.sortedByDescending { Fmt.date(it.scheduled?.ifEmpty { null } ?: it.published)?.toEpochSecond() ?: 0 }; else -> d.videos.sortedByDescending { v -> when (sort) { "views" -> v.views; "ctr" -> v.ctr; "impressions" -> v.impressions; "watched" -> v.watched; "likes" -> v.likes; else -> v.comments } ?: -1.0 } }
                itemsIndexed(l, key = { _, v -> v.id }) { i, v -> Stat(v, part(i, l.size), Modifier.animateItem().padding(bottom = 3.dp)) { if (!v.project.isNullOrEmpty()) nav.go(Store.route(v.project)) else openUrl(context, "https://youtu.be/${v.id}") } }
            }
        }
    }
}

@Composable
private fun Stat(v: VideoStat, shape: androidx.compose.ui.graphics.Shape, modifier: Modifier, open: () -> Unit) = Card(modifier, shape, pad = PaddingValues(12.dp), onClick = open) {
    val c = MaterialTheme.colorScheme
    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Thumb(v.thumb, Modifier.size(104.dp, 58.5.dp))
        Column(Modifier.weight(1f)) { Text(v.title, style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis); Dim(if (!v.scheduled.isNullOrEmpty()) "Goes public ${Fmt.whenIs(v.scheduled)}" else Fmt.day(v.published), style = MaterialTheme.typography.bodySmall) }
    }
    Row(Modifier.padding(top = 10.dp)) {
        listOf(Triple("Views", Fmt.short(v.views), false), Triple("Click rate", Fmt.pct(v.ctr), v.check.b("needs_repackaging")), Triple("Shown", Fmt.short(v.impressions), false), Triple("Watched", v.watched?.let { "${it.roundToInt()}%" } ?: "–", false), Triple("Likes", Fmt.short(v.likes), false)).forEach { (t, n, low) ->
            Column(Modifier.weight(1f)) { Text(n, color = if (low) c.error else c.onSurface, style = MaterialTheme.typography.titleSmall, maxLines = 1); Dim(t, style = MaterialTheme.typography.labelSmall, lines = 1) }
        }
    }
}

/** When to upload next, and what that's worked out from. */
@Composable
private fun NextFacts(d: Channel) {
    val n = d.next; val (title, more) = Fmt.verdict(n); val facts = buildList {
        n.o("last_video")?.let { add(Triple("Last video", it.s("title"), "${Fmt.num(it.f("views_last_24h"))} views in the last 24 h, ${Fmt.num(it.f("views_best_24h"))} at its best")) }
        n.a("ready_between").mapNotNull { (it as? JsonPrimitive)?.contentOrNull }.filter { it.isNotEmpty() }.let { if (it.size > 1) add(Triple("Goes quiet", "Between ${Fmt.whenIs(it[0])} and ${Fmt.whenIs(it[1])}", "")) }
        n.f("typical_push_hours")?.takeIf { it != 0.0 }?.let { add(Triple("Usual push", "%.1f days".format(java.util.Locale.US, it / 24) + n.a("history").size.let { s -> if (s > 0) ", from your last $s videos" else "" }, "")) }
        n.a("still_running").let { l -> if (l.isNotEmpty()) add(Triple("Still running", l.joinToString("\n") { it.s("title") }, "")) }
        n.a("already_scheduled").forEachIndexed { i, x -> add(Triple(if (i == 0) "Scheduled" else "", x.s("title"), x.s("scheduled").let { s -> if (Fmt.date(s) != null) Fmt.whenIs(s) else s })) }
    }
    Head("Next upload")
    Card(shape = RoundedCornerShape(28.dp), pad = PaddingValues(20.dp)) {
        if (title.isNotEmpty()) Text(title, style = MaterialTheme.typography.titleLargeEmphasized); Dim(more)
        facts.forEach { (k, t, note) -> Row(Modifier.padding(top = 12.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) { Dim(k, Modifier.width(92.dp), MaterialTheme.typography.labelLarge); Column(Modifier.weight(1f)) { Text(t, style = MaterialTheme.typography.bodyMedium); if (note.isNotEmpty()) Dim(note, style = MaterialTheme.typography.bodySmall) } } }
        n.a("notes").mapNotNull { (it as? JsonPrimitive)?.contentOrNull }.forEach { Dim(it, Modifier.padding(top = 10.dp), MaterialTheme.typography.bodySmall) }
    }
}

private fun nice(max: Double): Double { val p = 10.0.pow(floor(log10(if (max > 0) max else 1.0))); return listOf(1.0, 1.5, 2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0).map { it * p }.find { it >= max } ?: max }

/** One number over 28 days. Slide a finger over it to read a day; dots are the days a video came out. */
@Composable
private fun Chart(d: Channel, k: String) {
    val c = MaterialTheme.colorScheme; val days = d.daily; val vals = days.map { it.of(k) }; val known = vals.filterNotNull(); val top = nice(known.maxOrNull() ?: 1.0); val low = (known.minOrNull() ?: 0.0).let { if (it < 0) -nice(-it) else 0.0 }
    var at by remember(k) { mutableStateOf<Int?>(null) }; val text = rememberTextMeasurer(); val small = MaterialTheme.typography.labelSmall.copy(color = c.onSurfaceVariant)
    val name = METRICS.first { it.first == k }.second
    val out = remember(d) { d.videos.mapNotNull { v -> days.indexOfFirst { it.date == v.published.orEmpty().take(10) }.takeIf { it >= 0 }?.let { it to v.title } } }; val i = at
    Column(Modifier.padding(start = 12.dp, bottom = 8.dp).heightIn(min = 44.dp)) {
        Row(verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(8.dp)) { Text(if (i != null) say(k, vals[i]) else METRICS.first { it.first == k }.second, style = MaterialTheme.typography.titleLargeEmphasized); Dim(if (i != null) Fmt.day(days[i].date) else "each day", Modifier.padding(bottom = 2.dp)) }
        Dim(if (i != null) out.filter { it.first == i }.joinToString { "Published: ${it.second}" } else if (out.isNotEmpty()) "Dots are the days a video came out" else "", style = MaterialTheme.typography.bodySmall, lines = 1)
    }
    Canvas(Modifier.fillMaxWidth().height(200.dp).semantics { contentDescription = "Chart of $name for the last ${days.size} days" }.pointerInput(k, days) {
        val left = 44.dp.toPx()
        fun to(x: Float) { at = (((x - left) / (size.width - left)) * (days.size - 1)).roundToInt().coerceIn(0, days.lastIndex) }
        awaitEachGesture { val p = awaitFirstDown(false); to(p.position.x); val drag = awaitHorizontalTouchSlopOrCancellation(p.id) { e, _ -> e.consume(); to(e.position.x) }; if (drag != null) horizontalDrag(drag.id) { it.consume(); to(it.position.x) } }
    }) {
        val left = 44.dp.toPx(); val foot = 22.dp.toPx(); val head = 10.dp.toPx(); val w = size.width - left; val hgt = size.height - foot - head
        fun x(n: Int) = left + w * n / (days.size - 1).coerceAtLeast(1)
        fun y(v: Double) = head + ((1 - (v - low) / (top - low).let { if (it == 0.0) 1.0 else it }) * hgt).toFloat()
        listOf(low, low + (top - low) / 2, top).forEach { g ->
            drawLine(c.outlineVariant, Offset(left, y(g)), Offset(size.width, y(g)), 1.dp.toPx())
            val t = text.measure(if (k == "ctr") (if (g % 1 != 0.0) "%.1f%%" else "%.0f%%").format(java.util.Locale.US, g) else Fmt.short(g), small); drawText(t, topLeft = Offset(left - t.size.width - 8.dp.toPx(), y(g) - t.size.height / 2))
        }
        val line = Path(); var pen = false; vals.forEachIndexed { n, v -> if (v == null) pen = false else { if (pen) line.lineTo(x(n), y(v)) else line.moveTo(x(n), y(v)); pen = true } }
        if (known.size == vals.size) drawPath(Path().apply { addPath(line); lineTo(x(days.lastIndex), y(low)); lineTo(x(0), y(low)); close() }, Brush.verticalGradient(listOf(c.primary.copy(alpha = .28f), c.primary.copy(alpha = .03f))))
        drawPath(line, c.primary, style = Stroke(3.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round))
        out.forEach { (n, _) -> drawCircle(c.tertiary, 4.dp.toPx(), Offset(x(n), y(low))) }
        if (i != null) { drawLine(c.outline, Offset(x(i), head), Offset(x(i), y(low)), 1.5.dp.toPx(), pathEffect = PathEffect.dashPathEffect(floatArrayOf(10f, 8f))); vals[i]?.let { drawCircle(c.surfaceContainer, 8.dp.toPx(), Offset(x(i), y(it))); drawCircle(c.primary, 5.5.dp.toPx(), Offset(x(i), y(it))) } }
        listOf(0, days.size / 2, days.lastIndex).distinct().forEach { n -> val t = text.measure(Fmt.day(days[n].date), small); drawText(t, topLeft = Offset((x(n) - t.size.width / 2).coerceIn(left, size.width - t.size.width), size.height - t.size.height)) }
    }
}
