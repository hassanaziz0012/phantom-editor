package me.hassandev.phantom.editor.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.material3.pulltorefresh.PullToRefreshDefaults
import androidx.compose.material3.pulltorefresh.rememberPullToRefreshState
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import me.hassandev.phantom.editor.R
import me.hassandev.phantom.editor.data.Act
import me.hassandev.phantom.editor.data.Fmt
import me.hassandev.phantom.editor.data.Job
import me.hassandev.phantom.editor.data.Need
import me.hassandev.phantom.editor.data.Store
import me.hassandev.phantom.editor.data.a
import me.hassandev.phantom.editor.data.f
import me.hassandev.phantom.editor.data.o
import me.hassandev.phantom.editor.data.s

/** Pull down to ask the PC again. */
@Composable
fun Pull(refresh: () -> Unit, content: @Composable BoxScope.() -> Unit) {
    val scope = rememberCoroutineScope(); var busy by remember { mutableStateOf(false) }; val state = rememberPullToRefreshState(); val store = store
    PullToRefreshBox(
        busy, { busy = true; store.poke(); refresh(); scope.launch { delay(700); busy = false } }, Modifier.fillMaxSize(), state,
        indicator = { PullToRefreshDefaults.LoadingIndicator(state, busy, Modifier.align(Alignment.TopCenter)) }, content = content,
    )
}

private fun Need.video() = project?.takeIf { it.isNotEmpty() } ?: action?.route.orEmpty().let { r -> Route(r).let { if (it.page == "video") it[1] else "" } }

@Composable
fun Today() {
    val store = store; val nav = LocalNav.current; val state by store.state.live(); val videos by store.videos.live()
    val thumb = { n: Need -> n.video().let { id -> if (id.isEmpty()) null else videos?.projects?.find { it.id == id }?.thumb } }
    var why by remember { mutableStateOf(false) }; var all by rememberSaveable { mutableStateOf(false) }
    Page("Today", Fmt.longDate(), big = true, actions = { MainActions() }) { end ->
        val st = state ?: return@Page Missing(store.state)
        Pull({ store.state.load(); store.videos.load() }) {
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 4.dp, bottom = end)) {
                val live = st.jobs.filter { it.live }; val ch = st.channel; val next = ch.o("next_upload")
                if (st.today.isEmpty()) item("clear") { Clear(live.size, next) }
                else {
                    val first = st.today.first()
                    item("hero") { Hero(first, thumb(first), { store.run(it, first.title, first.detail) }) }
                    if (st.today.size > 1) {
                        val rest = st.today.drop(1); val few = if (all || rest.size <= 7) rest else rest.take(5); val n = few.size + if (few.size < rest.size) 1 else 0
                        item("head") { Head("Then", count = rest.size) }
                        itemsIndexed(few, key = { _, x -> x.id }) { i, x -> NeedRow(x, thumb(x), part(i, n), Modifier.animateItem().padding(bottom = 3.dp)) { store.run(it, x.title, x.detail) } }
                        if (few.size < rest.size) item("more") { More("Show ${rest.size - few.size} more", part(n - 1, n)) { all = true } }
                    }
                }
                if (live.isNotEmpty()) {
                    item("working") { Head("Working now") }
                    itemsIndexed(live.take(6), key = { _, j -> "job" + j.id }) { i, j -> Working(j, part(i, live.size.coerceAtMost(6)), Modifier.animateItem().padding(bottom = 3.dp)) { nav.go("/jobs/${j.id}") } }
                }
                if (ch.o("totals").f("views") != null) item("numbers") { Head("Last 28 days"); Numbers(ch.o("totals"), ch.o("previous")) { nav.go("/channel") } }
                item("pair") {
                    val last = listOf("newest_video", "last_video", "newest", "video").firstNotNullOfOrNull { ch.o(it) }
                    Column(verticalArrangement = Arrangement.spacedBy(12.dp), modifier = Modifier.padding(top = 12.dp)) {
                        if (last != null) Last(last, last.s("project").let { id -> videos?.projects?.find { it.id == id }?.thumb }) { nav.go(last.s("project").let { if (it.isEmpty()) "/channel" else Store.route(it) }) }
                        NextUpload(next) { why = true }
                    }
                }
            }
        }
    }
    if (why) Why(state?.channel.o("next_upload")) { why = false }
}

@Composable
private fun Hero(n: Need, thumb: String?, run: (Act) -> Unit) {
    val h = LocalHue.current
    Surface(Modifier.fillMaxWidth(), RoundedCornerShape(36.dp), h.hero, h.onHero) {
        Column(Modifier.padding(10.dp)) {
            if (thumb != null) Thumb(thumb, Modifier.fillMaxWidth().aspectRatio(16f / 9), corner = 26, width = 960)
            Column(Modifier.padding(start = 14.dp, end = 14.dp, top = if (thumb != null) 16.dp else 18.dp, bottom = 8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(n.title, style = MaterialTheme.typography.headlineLargeEmphasized)
                if (n.detail.isNotBlank()) Text(n.detail.trim(), style = MaterialTheme.typography.bodyLarge, maxLines = 4, overflow = TextOverflow.Ellipsis)
                Row(Modifier.padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(4.dp), verticalAlignment = Alignment.CenterVertically) {
                    n.action?.let { a -> Btn(a.label, kind = Kind.Hero, icon = if (a.route.endsWith("/upload")) R.drawable.i_upload else null, big = true) { run(a) } }
                    n.secondary?.let { a -> TextButton({ run(a) }, ButtonDefaults.shapes(), colors = ButtonDefaults.textButtonColors(contentColor = h.onHero)) { Text(a.label) } }
                }
            }
        }
    }
}

private data class Look(val icon: Int, val color: Color, val on: Color)
@Composable
private fun look(kind: String): Look {
    val c = MaterialTheme.colorScheme
    return when {
        "recording" in kind -> Look(R.drawable.i_recording, c.tertiaryContainer, c.onTertiaryContainer)
        "question" in kind -> Look(R.drawable.i_ask, c.primaryContainer, c.onPrimaryContainer)
        "fail" in kind -> Look(R.drawable.i_warn, c.errorContainer, c.onErrorContainer)
        "short" in kind -> Look(R.drawable.i_shorts, c.surfaceContainerHighest, c.onSurfaceVariant)
        "idea" in kind -> Look(R.drawable.i_ideas, c.surfaceContainerHighest, c.onSurfaceVariant)
        kind == "finished" -> Look(R.drawable.i_trash_clock, c.surfaceContainerHighest, c.onSurfaceVariant)
        "announce" in kind || "post" in kind -> Look(R.drawable.i_send, c.surfaceContainerHighest, c.onSurfaceVariant)
        "repackage" in kind -> Look(R.drawable.i_fell, c.errorContainer, c.onErrorContainer)
        else -> Look(R.drawable.i_film, c.surfaceContainerHighest, c.onSurfaceVariant)
    }
}

@Composable
private fun NeedRow(n: Need, thumb: String?, shape: androidx.compose.ui.graphics.Shape, modifier: Modifier, run: (Act) -> Unit) {
    val l = look(n.kind)
    Card(modifier, shape, pad = PaddingValues(start = 12.dp, end = 12.dp, top = 12.dp, bottom = 8.dp), onClick = n.action?.takeIf { it.type == "open" }?.let { a -> { run(a) } }) {
        Row(horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            if (thumb != null && "recording" !in n.kind) Box {
                Thumb(thumb, Modifier.size(104.dp, 58.5.dp))
                if (l.icon != R.drawable.i_film) Box(Modifier.align(Alignment.BottomEnd).padding(4.dp).size(22.dp).clip(CircleShape).background(l.color), contentAlignment = Alignment.Center) { Ic(l.icon, Modifier.size(14.dp), l.on) }
            } else Sign(l.icon, 52.dp, l.color, l.on)
            Column(Modifier.weight(1f).heightIn(min = 52.dp), verticalArrangement = Arrangement.Center) {
                Text(n.title, style = MaterialTheme.typography.titleMedium, maxLines = 3, overflow = TextOverflow.Ellipsis)
                if (n.detail.isNotBlank()) Dim(n.detail.split(Regex("\\s+")).joinToString(" "), lines = 3)
            }
        }
        if (n.action != null || n.secondary != null) FlowRow(Modifier.fillMaxWidth().padding(top = 4.dp), horizontalArrangement = Arrangement.End, itemVerticalAlignment = Alignment.CenterVertically) {
            n.secondary?.let { a -> Btn(a.label, kind = Kind.Quiet) { run(a) } }
            Spacer(Modifier.width(4.dp))
            n.action?.let { a -> Btn(a.label) { run(a) } }
        }
    }
}

@Composable
private fun Clear(live: Int, next: JsonObject?) {
    val c = MaterialTheme.colorScheme; val slot = next.s("suggested_slot")
    Card(Modifier, RoundedCornerShape(36.dp), c.tertiaryContainer, c.onTertiaryContainer, PaddingValues(24.dp)) {
        Sign(R.drawable.i_check, 72.dp, c.onTertiaryContainer, c.tertiaryContainer, MaterialShapes.Sunny.toShape())
        Text("Nothing needs you right now", Modifier.padding(top = 20.dp, bottom = 6.dp), style = MaterialTheme.typography.headlineLargeEmphasized)
        Text(listOfNotNull(if (live > 0) "${Fmt.plural(live, "job")} still going." else null, if (slot.isNotEmpty()) "Next good upload slot: ${Fmt.whenIs(slot)}." else null).joinToString(" ").ifEmpty { "Enjoy it." }, style = MaterialTheme.typography.bodyLarge)
    }
}

/** What a job is doing, in words, and how far it is when it knows. */
fun Job.now() = when (status) { "running" -> doing.orEmpty().ifEmpty { "Running" }; "waiting_pc" -> "Waiting for the PC"; else -> "In line" }
@Composable
fun Working(j: Job, shape: androidx.compose.ui.graphics.Shape, modifier: Modifier = Modifier, open: () -> Unit) {
    val runs = j.status == "running"
    Card(modifier, shape, onClick = open) {
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(j.title, Modifier.weight(1f), style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (runs && j.progress != null) Text("${Math.round(j.progress * 100)}%", color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.titleMediumEmphasized)
        }
        Dim(listOfNotNull(j.now(), j.project?.takeIf { it.isNotEmpty() }).joinToString(" · "), lines = 1)
        if (runs) Going(j.progress, Modifier.padding(top = 12.dp, bottom = 2.dp))
    }
}

/** A number with what it did since the month before. */
@Composable
fun Tile(label: String, value: String, change: String, modifier: Modifier = Modifier, color: Color, on: Color, big: Boolean = false, note: String = "", onClick: (() -> Unit)? = null) {
    Surface(modifier.clip(RoundedCornerShape(28.dp)).then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier), RoundedCornerShape(28.dp), color, on) {
        Column(Modifier.padding(horizontal = 18.dp, vertical = 16.dp)) {
            Text(label, style = MaterialTheme.typography.labelLarge, maxLines = 1)
            BasicFit(value, if (big) MaterialTheme.typography.displayLargeEmphasized else MaterialTheme.typography.headlineLargeEmphasized)
            Text(change.ifEmpty { " " } + note, style = MaterialTheme.typography.labelMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}
/** A big number, smaller only when it doesn't fit. */
@Composable
fun BasicFit(text: String, style: TextStyle) = Text(text, style = style, maxLines = 1, autoSize = androidx.compose.foundation.text.TextAutoSize.StepBased(minFontSize = style.fontSize * .5f, maxFontSize = style.fontSize))

@Composable
private fun Numbers(now: JsonObject?, was: JsonObject?, open: () -> Unit) {
    val c = MaterialTheme.colorScheme; val h = LocalHue.current
    fun move(k: String, points: Boolean = false) = Fmt.change(now.f(k), was.f(k), points)
    val views = move("views"); val subs = move("subscribers"); val ctr = move("ctr", true)
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Tile("Views", Fmt.big(now.f("views")), views?.first.orEmpty(), Modifier.fillMaxWidth(), h.stat, h.onStat, true, if (views == null || views.first == "same") "" else " on the month before", open)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            @Composable fun small(label: String, v: String, m: Pair<String, Boolean>?) = Tile(label, v, m?.first.orEmpty(), Modifier.weight(1f), if (m?.second == true) c.errorContainer else c.secondaryContainer, if (m?.second == true) c.onErrorContainer else c.onSecondaryContainer, onClick = open)
            small("New subscribers", (if ((now.f("subscribers") ?: 0.0) > 0) "+" else "") + Fmt.num(now.f("subscribers")), subs)
            small("Click rate", Fmt.pct(now.f("ctr")), ctr)
        }
    }
}

@Composable
private fun Last(v: JsonObject, thumb: String?, open: () -> Unit) = Card(onClick = open, pad = PaddingValues(12.dp), shape = RoundedCornerShape(28.dp)) {
    Row(horizontalArrangement = Arrangement.spacedBy(14.dp)) {
        Thumb(v.s("thumb").ifEmpty { thumb.orEmpty() }, Modifier.size(120.dp, 67.5.dp), corner = 18)
        Column(Modifier.weight(1f)) {
            Dim("Last video, ${Fmt.ago(v.s("published"))}", style = MaterialTheme.typography.labelMedium)
            Text(v.s("title"), style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
    }
    Row(Modifier.padding(top = 12.dp, start = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        listOf("Views" to Fmt.short(v.f("views")), "Click rate" to Fmt.pct(v.f("ctr")), "Watched" to Fmt.pct(v.f("avg_view_pct"))).forEach { (l, n) -> Column(Modifier.weight(1f)) { Text(n, style = MaterialTheme.typography.titleLargeEmphasized); Dim(l, style = MaterialTheme.typography.labelMedium) } }
    }
}

@Composable
private fun NextUpload(next: JsonObject?, why: () -> Unit) = Card(shape = RoundedCornerShape(28.dp), pad = PaddingValues(start = 20.dp, top = 16.dp, bottom = 16.dp, end = 8.dp), onClick = why) {
    val (title, more) = Fmt.verdict(next)
    Row(verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Dim("Next upload", style = MaterialTheme.typography.labelMedium)
            if (title.isNotEmpty()) Text(title, style = MaterialTheme.typography.titleLargeEmphasized)
            Dim(more)
        }
        IconBtn(R.drawable.i_info, "How this is decided", onClick = why)
    }
}

/** How the time of the next upload is decided, step by step. */
@Composable
private fun Why(next: JsonObject?, close: () -> Unit) = Sheet(close) {
    val store = store; val c = MaterialTheme.colorScheme; val steps = next.a("why")
    Text("Next upload", style = MaterialTheme.typography.headlineSmallEmphasized)
    Dim(if (steps.isEmpty()) "The steps show after the next look at your channel numbers." else "Phantom asks these about your newest long video, in this order. Checked ${Fmt.ago(next.s("checked_at"))}.")
    steps.forEachIndexed { i, w ->
        val state = w.s("state"); val passed = state == "yes" || state == "found"; val holds = state == "no"
        Row(Modifier.padding(top = 4.dp), horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            Box(Modifier.size(28.dp).clip(CircleShape).background(if (passed) c.tertiaryContainer else if (holds) c.secondaryContainer else c.surfaceContainerHighest), contentAlignment = Alignment.Center) {
                if (passed) Ic(R.drawable.i_check, Modifier.size(18.dp), c.onTertiaryContainer) else Text("${i + 1}", style = MaterialTheme.typography.labelMediumEmphasized, color = if (holds) c.onSecondaryContainer else c.onSurfaceVariant)
            }
            Column(Modifier.weight(1f)) {
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) { Text(w.s("ask"), Modifier.weight(1f), style = MaterialTheme.typography.titleMedium); Text(Fmt.times(w.s("answer")), Modifier.widthIn(max = 150.dp), textAlign = TextAlign.End, style = MaterialTheme.typography.titleMedium, color = c.primary) }
                Dim(Fmt.times(w.s("text")))
            }
        }
    }
    Btn("Check again", Modifier.align(Alignment.End), Kind.Quiet, R.drawable.i_refresh) { store.refresh("channel", "Refreshing channel numbers"); close() }
}
