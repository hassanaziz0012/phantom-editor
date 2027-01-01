package me.hassandev.phantom.editor.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.launch
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import me.hassandev.phantom.editor.R
import me.hassandev.phantom.editor.data.Fmt
import me.hassandev.phantom.editor.data.Idea
import me.hassandev.phantom.editor.data.Job
import me.hassandev.phantom.editor.data.Place
import me.hassandev.phantom.editor.data.Recording
import me.hassandev.phantom.editor.data.Step
import me.hassandev.phantom.editor.data.Store
import me.hassandev.phantom.editor.data.Video
import me.hassandev.phantom.editor.data.b
import me.hassandev.phantom.editor.data.o
import me.hassandev.phantom.editor.data.s
import me.hassandev.phantom.editor.net.Fail

/** Most actionable first; the words say what the group is waiting for. */
private val STAGES = listOf(
    Triple(10, "Needs Repackaging", "a new title or thumbnail"), Triple(7, "Ready to Schedule", "pick a date and upload"), Triple(8, "Scheduled", "has a date, not on YouTube yet"), Triple(6, "Needs Details", "a title, links and the rest"),
    Triple(5, "B-roll", "needs B-roll, or skip it"), Triple(4, "Recorded", "needs processing"), Triple(3, "Needs Recording", "has its outline and thumbnail"), Triple(2, "Needs Thumbnail", "recorded or not"), Triple(1, "New", "needs an outline"),
    Triple(11, "Repurpose", "make Shorts from it"), Triple(9, "Uploaded", "done"),
)

/** A B-roll render that's going, in words. It runs outside the app, so there's no job to look at. */
fun Video.rendering(): String? = render?.takeIf { it.state == "running" }?.let { r ->
    listOf("${((r.share ?: 0f) * 100).toInt()}%", Fmt.left(r.left)).filter { it.isNotEmpty() }.joinToString(", ")
}
fun Video.renderName() = if (render?.test == true) "Rendering a short test" else "Rendering B-roll"
/** The last render ended without a finished video. */
fun Video.stopped() = render?.takeIf { it.state == "failed" }?.let { if (it.text.isNullOrEmpty()) "The B-roll render stopped." else "The B-roll render stopped at: ${it.text}." }

@Composable
fun Videos() {
    val store = store; val nav = LocalNav.current; val data by store.videos.live(); val recs by store.recordings.live(); val state by store.state.live()
    var q by rememberSaveable { mutableStateOf("") }; var stage by rememberSaveable { mutableIntStateOf(0) }; var allDone by rememberSaveable { mutableStateOf(false) }; var held by remember { mutableStateOf<Video?>(null) }
    val list = rememberLazyListState(); var menu by rememberSaveable { mutableStateOf(false) }; var making by rememberSaveable { mutableStateOf(false) }
    BackHandler(menu) { menu = false }
    Page("Videos", big = true, actions = { MainActions() }, fab = { NewMenu(menu, { menu = it }, { making = true }) { nav.go("/outline") } }) { end ->
        val all = data?.projects ?: return@Page Missing(store.videos)
        val words = q.lowercase().split(' ').filter { it.isNotEmpty() }
        val hits = all.filter { p -> val t = "${p.title} ${p.name} ${p.stageName}".lowercase(); words.all { it in t } }
        Pull({ store.videos.load(); store.recordings.load() }) {
            LazyColumn(Modifier.fillMaxSize(), list, contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = end + 88.dp)) {
                item("find") { Find(q, "Search your videos") { q = it } }
                item("stages") {
                    LazyRow(Modifier.padding(top = 10.dp).bleed(16.dp), contentPadding = PaddingValues(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        items(listOf(Triple(0, "All", "")) + STAGES.filter { s -> all.any { it.stage == s.first } }, key = { it.first }) { (n, name) ->
                            FilterChip(stage == n, { stage = if (stage == n) 0 else n }, { Text(name) }, trailingIcon = { Text("${if (n == 0) all.size else all.count { it.stage == n }}", style = MaterialTheme.typography.labelMediumEmphasized) }, shape = CircleShape)
                        }
                    }
                }
                val news = recs?.recordings.orEmpty()
                if (news.isNotEmpty() && words.isEmpty() && stage == 0) item("recordings") {
                    val n = news.count { !it.writing && it.moving == null }; val c = MaterialTheme.colorScheme
                    Card(Modifier.padding(top = 14.dp), color = c.tertiaryContainer, on = c.onTertiaryContainer, pad = PaddingValues(14.dp), onClick = { nav.go("/videos/sort") }) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                            Sign(R.drawable.i_recording, 48.dp, c.onTertiaryContainer, c.tertiaryContainer)
                            Column(Modifier.weight(1f)) { Text(if (n > 0) "${Fmt.plural(n, "recording")} to sort" else "New recordings", style = MaterialTheme.typography.titleMedium); Text(if (n > 0) "Put each one in its video" else "One is still being recorded or moved", style = MaterialTheme.typography.bodyMedium) }
                            Ic(R.drawable.i_right)
                        }
                    }
                }
                if (all.isEmpty()) item("none") { Nothing(R.drawable.i_videos, "No videos yet", "Start one from an idea, or make a new one.", button = "New video") { making = true } }
                else if (hits.isEmpty()) item("none") { Nothing(R.drawable.i_search, "No video matches", "Try fewer words.") }
                STAGES.filter { stage == 0 || stage == it.first }.forEach { (n, name, hint) ->
                    val mine = hits.filter { it.stage == n }; if (mine.isEmpty()) return@forEach
                    val few = if (n != 9 || q.isNotEmpty() || allDone || stage == 9 || mine.size <= 6) mine else mine.take(5); val rows = few.size + if (few.size < mine.size) 1 else 0
                    item("s$n") { Head(name, count = mine.size, note = hint) }
                    itemsIndexed(few, key = { _, p -> p.id }) { i, p -> VideoRow(p, p.work(state?.jobs.orEmpty()), part(i, rows), Modifier.animateItem().padding(bottom = 3.dp), { nav.go(Store.route(p.id)) }) { held = p } }
                    if (few.size < mine.size) item("more$n") { More("Show ${mine.size - few.size} more", part(rows - 1, rows)) { allDone = true } }
                }
            }
        }
    }
    held?.let { p -> VideoSheet(p, p.work(state?.jobs.orEmpty())) { held = null } }
    if (making) NewVideo(null) { making = false }
}

/** Lets a row that scrolls sideways reach the edges of the screen. */
fun Modifier.bleed(by: androidx.compose.ui.unit.Dp) = this.layout { m, c ->
    val w = by.roundToPx(); val p = m.measure(c.copy(maxWidth = c.maxWidth + 2 * w, minWidth = 0)); layout(c.maxWidth, p.height) { p.place(-w, 0) }
}

fun Video.work(jobs: List<Job>) = jobs.find { it.id == job && (it.status == "running" || it.status == "queued") } ?: jobs.find { it.project == id && it.live }

@Composable
fun Find(q: String, hint: String, modifier: Modifier = Modifier, type: (String) -> Unit) = TextField(
    q, type, modifier.fillMaxWidth(), placeholder = { Text(hint) }, leadingIcon = { Ic(R.drawable.i_search) }, trailingIcon = if (q.isEmpty()) null else ({ IconBtn(R.drawable.i_close, "Clear") { type("") } }),
    singleLine = true, shape = CircleShape, keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
    colors = LocalHue.current.field.let { TextFieldDefaults.colors(focusedContainerColor = it, unfocusedContainerColor = it, focusedIndicatorColor = androidx.compose.ui.graphics.Color.Transparent, unfocusedIndicatorColor = androidx.compose.ui.graphics.Color.Transparent) },
)

/** How far a video is, one piece for each step. */
@Composable
fun Steps(steps: List<Step>, modifier: Modifier = Modifier, height: androidx.compose.ui.unit.Dp = 4.dp) {
    val c = MaterialTheme.colorScheme
    Row(modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(3.dp)) { steps.forEach { s -> Box(Modifier.weight(1f).height(height).clip(CircleShape).background(if (s.done) c.tertiary else if (s.current) c.primary else c.surfaceContainerHighest)) } }
}

@Composable
private fun VideoRow(p: Video, job: Job?, shape: Shape, modifier: Modifier, open: () -> Unit, hold: () -> Unit) {
    val r = p.rendering(); val busy = r != null || job != null; val c = MaterialTheme.colorScheme
    Card(modifier, shape, pad = PaddingValues(10.dp), onClick = open, onLong = hold) {
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
            Thumb(p.thumb, Modifier.size(112.dp, 63.dp), p.duration?.let { Fmt.clock(it) }.orEmpty(), 14)
            Column(Modifier.weight(1f)) {
                Text(p.shown, style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
                val stopped = p.stopped()
                Text(
                    when { r != null -> "${p.renderName()}: $r"; job != null -> job.now(); stopped != null -> stopped; else -> p.next }, Modifier.padding(top = 1.dp),
                    if (busy) c.primary else if (stopped != null) c.error else c.onSurfaceVariant, style = MaterialTheme.typography.bodySmall, maxLines = 2, overflow = TextOverflow.Ellipsis,
                )
            }
        }
        if (busy) LinearProgressIndicator({ p.render?.takeIf { r != null }?.share ?: job?.progress ?: 0f }, Modifier.padding(top = 10.dp).fillMaxWidth(), c.primary, c.secondaryContainer, drawStopIndicator = {})
        else if (p.stage != 9) Steps(p.steps, Modifier.padding(top = 10.dp))
    }
}

/** What he can do with a video without opening it: hold it in the list. */
@Composable
private fun VideoSheet(p: Video, job: Job?, close: () -> Unit) = Sheet(close) {
    val store = store; val nav = LocalNav.current; val context = LocalContext.current
    Thumb(p.thumb, Modifier.fillMaxWidth().aspectRatio(16f / 9), p.duration?.let { Fmt.clock(it) }.orEmpty(), 24, 960)
    Text(p.shown, style = MaterialTheme.typography.titleLargeEmphasized)
    Dim(p.stopped() ?: p.next)
    Column {
        val act = p.action?.takeIf { job == null && p.rendering() == null }
        if (act != null) SheetRow(R.drawable.i_right, act.label, true) { close(); store.run(act, p.shown) }
        if (job != null) SheetRow(R.drawable.i_jobs, "See the job") { close(); nav.go("/jobs/${job.id}") }
        if (p.stage == 5 && act != null) SheetRow(R.drawable.i_forward10, "Skip B-roll") { close(); store.skipBroll(p.id, p.shown, true) }
        if (!p.yt.isNullOrEmpty()) { SheetRow(R.drawable.i_out, "Open on YouTube") { close(); openUrl(context, p.yt) }; if (act?.path?.endsWith("/keep") != true) SheetRow(if (p.kept) R.drawable.i_keep_fill else R.drawable.i_keep, if (p.kept) "Don't keep its folder" else "Keep its folder") { close(); store.keepVideo(p.id, p.shown, !p.kept) } }
        SheetRow(R.drawable.i_film, "Open the video") { close(); nav.go(Store.route(p.id)) }
    }
}
@Composable
fun SheetRow(icon: Int, text: String, main: Boolean = false, onClick: () -> Unit) {
    val c = MaterialTheme.colorScheme
    Surface(onClick, Modifier.fillMaxWidth().padding(vertical = 2.dp), shape = RoundedCornerShape(16.dp), color = if (main) c.secondaryContainer else c.surfaceContainerLow, contentColor = if (main) c.onSecondaryContainer else c.onSurface) {
        Row(Modifier.padding(horizontal = 16.dp, vertical = 14.dp), horizontalArrangement = Arrangement.spacedBy(16.dp), verticalAlignment = Alignment.CenterVertically) { Ic(icon); Text(text, style = MaterialTheme.typography.titleMedium) }
    }
}

@Composable
private fun NewMenu(open: Boolean, set: (Boolean) -> Unit, video: () -> Unit, outline: () -> Unit) {
    FloatingActionButtonMenu(open, {
        ToggleFloatingActionButton(open, set, containerColor = ToggleFloatingActionButtonDefaults.containerColor(LocalHue.current.hero, MaterialTheme.colorScheme.primary)) {
            Ic(if (checkedProgress > .5f) R.drawable.i_close else R.drawable.i_add, Modifier.size(24.dp), if (checkedProgress > .5f) MaterialTheme.colorScheme.onPrimary else LocalHue.current.onHero, if (open) "Close" else "New")
        }
    }, Modifier.offset(16.dp, 16.dp)) {
        FloatingActionButtonMenuItem({ set(false); video() }, { Text("New video") }, { Ic(R.drawable.i_film) })
        FloatingActionButtonMenuItem({ set(false); outline() }, { Text("Read an outline") }, { Ic(R.drawable.i_read) })
    }
}

/** A new video, empty or from an idea. */
@Composable
fun NewVideo(idea: Idea?, close: () -> Unit) {
    val store = store; val nav = LocalNav.current; val scope = rememberCoroutineScope(); val focus = remember { FocusRequester() }
    var name by rememberSaveable { mutableStateOf(idea?.idea.orEmpty().lines().first().filter { it !in "\\/:*?\"<>|" }.take(80).trim()) }; var error by remember { mutableStateOf("") }; var busy by remember { mutableStateOf(false) }
    val make = {
        if (name.isBlank()) error = "Give it a name first." else if (!busy) {
            busy = true; error = ""
            scope.launch {
                try {
                    val r = store.link.ask("POST", "/api/projects", buildJsonObject { put("name", name.trim()); idea?.let { put("idea_id", it.id) } })
                    store.videos.old(); store.state.old(); close(); nav.go(Store.route(r.s("id").ifEmpty { r.o("project").s("id") }.ifEmpty { name.trim() }, "outline"))
                } catch (e: Fail) { error = if (e.away) "Videos live on the PC. Try again when it's back." else e.message.orEmpty() } finally { busy = false }
            }
        }
    }
    Sheet(close) {
        Text(if (idea != null) "Make it a video" else "New video", style = MaterialTheme.typography.headlineSmallEmphasized)
        Dim("This makes its folder on the PC, with an outline to fill in.")
        TextField(
            name, { name = it.replace("\n", ""); error = "" }, Modifier.fillMaxWidth().focusRequester(focus), label = { Text("Name") }, isError = error.isNotEmpty(), supportingText = if (error.isEmpty()) null else ({ Text(error) }), shape = FieldShape, colors = fieldColors(),
            maxLines = 3, keyboardOptions = KeyboardOptions(KeyboardCapitalization.Sentences, imeAction = ImeAction.Done), keyboardActions = KeyboardActions { make() },
        )
        Btn(if (busy) "Making it" else "Make the video", Modifier.fillMaxWidth(), Kind.Go, big = true, enabled = !busy, onClick = make)
        LaunchedEffect(Unit) { focus.requestFocus() }
    }
}

// ── Recordings to sort ───────────────────────────────────────────────────────
@Composable
fun Sorting() {
    val store = store; val data by store.recordings.live(); val videos by store.videos.live(); val place by store.place.collectAsStateWithLifecycle(); val state by store.state.live(); val nav = LocalNav.current
    var pick by remember { mutableStateOf<Recording?>(null) }; var making by remember { mutableStateOf(false) }; val scope = rememberCoroutineScope()
    Page("New recordings") { end ->
        val d = data ?: return@Page Missing(store.recordings)
        val n = d.recordings.count { !it.writing && it.moving == null }
        val claude = state?.today?.find { it.kind == "recording_unsorted" }?.secondary
        if (d.recordings.isEmpty()) return@Page Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { Nothing(R.drawable.i_recording, "No recordings to sort", "New ones show up here when you stop recording.") }
        LazyColumn(contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = end)) {
            item {
                Dim(when { place !is Place.On -> "Your videos are on the PC. You can sort these when it's back."; n == 0 -> "Nothing to sort yet."; d.candidates.isNotEmpty() -> "Tap one and pick the video it belongs to."; videos?.projects.isNullOrEmpty() -> "There are no videos yet. Make a new one for each of these first."; else -> "Every video already has a recording. Make a new video for each of these first." }, Modifier.padding(4.dp, 4.dp, 4.dp, 12.dp))
            }
            itemsIndexed(d.recordings, key = { _, r -> r.file }) { i, r ->
                val busy = if (r.writing) "Still recording" else r.moving?.let { "Moving to $it" }; val c = MaterialTheme.colorScheme
                Card(Modifier.animateItem().padding(bottom = 3.dp), part(i, d.recordings.size), onClick = if (busy == null && place is Place.On && d.candidates.isNotEmpty()) ({ pick = r }) else null) {
                    Row(horizontalArrangement = Arrangement.spacedBy(14.dp), verticalAlignment = Alignment.CenterVertically) {
                        Sign(R.drawable.i_recording, 48.dp, c.tertiaryContainer, c.onTertiaryContainer)
                        Column(Modifier.weight(1f)) {
                            Text(Fmt.whenIs(r.at).replaceFirstChar { it.uppercase() }, style = MaterialTheme.typography.titleMedium)
                            Dim(busy ?: listOfNotNull(r.duration?.let { "${Fmt.clock(it)} long" }, Fmt.size(r.size), if (r.mistakes) "mistakes marked" else null).joinToString(", "))
                        }
                        if (busy == null) Ic(R.drawable.i_right, tint = c.onSurfaceVariant)
                    }
                }
            }
            item {
                FlowRow(Modifier.padding(top = 12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Btn("New video", icon = R.drawable.i_add) { making = true }
                    if (n > 0 && claude != null) Btn(claude.label, kind = Kind.Quiet, icon = R.drawable.i_robot) { store.run(claude); nav.back() }
                }
            }
        }
    }
    if (making) NewVideo(null) { making = false }
    pick?.let { r ->
        Sheet({ pick = null }) {
            Text("Which video is it?", style = MaterialTheme.typography.headlineSmallEmphasized); Dim("Recorded ${Fmt.whenIs(r.at)}${r.duration?.let { ", ${Fmt.clock(it)} long" }.orEmpty()}")
            LazyColumn { items(data?.candidates.orEmpty()) { id ->
                val v = videos?.projects?.find { it.id == id }
                SheetRow(R.drawable.i_film, v?.shown ?: id) {
                    pick = null
                    scope.launch {
                        val a = store.tell("POST", "/api/recordings/assign", buildJsonObject { put("file", r.file); put("project", id) })
                        if (a != null) store.say(if (a.b("moving")) "Moving the recording" else "Recording filed", v?.shown ?: id); store.recordings.load(); store.videos.old(); store.state.old()
                    }
                }
            } }
        }
    }
}
