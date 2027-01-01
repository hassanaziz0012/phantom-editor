package me.hassandev.phantom.editor.ui

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.rememberTransformableState
import androidx.compose.foundation.gestures.transformable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.put
import me.hassandev.phantom.editor.R
import me.hassandev.phantom.editor.data.Detail
import me.hassandev.phantom.editor.data.Flag
import me.hassandev.phantom.editor.data.Fmt
import me.hassandev.phantom.editor.data.Job
import me.hassandev.phantom.editor.data.Post
import me.hassandev.phantom.editor.data.Question
import me.hassandev.phantom.editor.data.Range
import me.hassandev.phantom.editor.data.Store
import me.hassandev.phantom.editor.data.Video
import me.hassandev.phantom.editor.data.a
import me.hassandev.phantom.editor.data.o
import me.hassandev.phantom.editor.data.s
import me.hassandev.phantom.editor.net.Fail

private val TABS = listOf("watch" to "Watch", "cuts" to "Cuts", "package" to "Title", "details" to "Details", "outline" to "Outline", "files" to "Files")

/** Where a video opens: at what it needs now. */
private fun home(p: Video, d: Detail?) = when {
    p.stage <= 1 -> "outline"; p.stage == 2 || p.stage == 10 -> "package"; p.stage == 4 && d?.hasMistakes == true && !d.hasCuts -> "cuts"
    d?.media?.final != null || d?.media?.raw != null -> "watch"; d == null && p.duration != null -> "watch"; else -> "outline"
}

@Composable
fun VideoPage(id: String, asked: String) {
    val store = store; val nav = LocalNav.current; val context = LocalContext.current; val box = remember(id) { store.video(id) }
    val d by box.live(); val list by store.videos.live(); val state by store.state.live()
    val p = d?.brief ?: list?.projects?.find { it.id == id }
    var settled by rememberSaveable { mutableStateOf("") } // stays on the tab it opened with, whatever changes on the PC
    val tab = if (TABS.any { it.first == asked }) asked else settled.ifEmpty { p?.let { home(it, d) } ?: "watch" }
    LaunchedEffect(d != null) { if (d != null && settled.isEmpty()) settled = tab }
    DisposableEffect(id) { onDispose { store.drafts.flushAll(); store.drafts.tidy(id) } }
    val deck = rememberDeck(); var menu by remember { mutableStateOf(false) }; var full by rememberSaveable { mutableStateOf(false) }

    Page(p?.shown ?: id, p?.stageName.orEmpty(), actions = {
        if (p != null) Box {
            IconBtn(R.drawable.i_more, "More") { menu = true }
            DropdownMenu(menu, { menu = false }, shape = RoundedCornerShape(16.dp)) {
                @Composable fun item(t: String, i: Int, f: () -> Unit) = DropdownMenuItem({ Text(t) }, { menu = false; f() }, leadingIcon = { Ic(i) })
                if (!p.yt.isNullOrEmpty()) {
                    item("Open on YouTube", R.drawable.i_out) { openUrl(context, p.yt) }; item("Copy the link", R.drawable.i_link) { copy(context, p.yt) }
                    item(if (p.kept) "Don't keep its folder" else "Keep its folder", if (p.kept) R.drawable.i_keep_fill else R.drawable.i_keep) { store.keepVideo(id, p.shown, !p.kept) }
                }
                if (p.yt.isNullOrEmpty() && d?.brollMade == false) item(if (d?.brollSkipped == true) "Make B-roll after all" else "Skip B-roll", R.drawable.i_film) { store.skipBroll(id, p.shown, d?.brollSkipped != true) }
                item("Read the outline", R.drawable.i_read) { nav.go(Store.route(id, "read")) }
                item("Refresh", R.drawable.i_refresh) { store.poke(); box.load() }
            }
        }
    }) { end ->
        if (p == null) return@Page Missing(box)
        Column(Modifier.fillMaxSize()) {
            SecondaryScrollableTabRow(TABS.indexOfFirst { it.first == tab }.coerceAtLeast(0), edgePadding = 8.dp, containerColor = MaterialTheme.colorScheme.surface, divider = {}) {
                TABS.forEach { (k, t) -> Tab(tab == k, { store.drafts.flushAll(); deck.pause(); settled = k; nav.go(Store.route(id, k)) }, text = { Text(t, style = MaterialTheme.typography.labelLarge) }, unselectedContentColor = MaterialTheme.colorScheme.onSurfaceVariant) }
            }
            val detail = d
            if (detail == null) { Column(Modifier.padding(16.dp)) { Next(p, null, state?.jobs.orEmpty(), tab) }; Missing(box) } else key(tab) {
                val top: @Composable () -> Unit = { Next(p, detail, state?.jobs.orEmpty(), tab); Posts(id, detail) }
                when (tab) {
                    "watch" -> Watch(id, p, detail, deck, full, { full = it }, end, top)
                    "cuts" -> Cuts(id, p, detail, deck, full, { full = it }, end, top)
                    "package" -> Package(id, p, detail, end, top)
                    "details" -> Details(id, p, detail, end, top)
                    "outline" -> Outline(id, detail, end, top)
                    else -> Files(id, detail, end, top)
                }
            }
        }
    }
}

fun copy(c: android.content.Context, text: String) { c.getSystemService(android.content.ClipboardManager::class.java).setPrimaryClip(android.content.ClipData.newPlainText("Phantom", text)) } // Android says itself that it's copied

@Composable
fun Scroll(end: Dp, content: @Composable ColumnScope.() -> Unit) = Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(start = 16.dp, end = 16.dp, top = 12.dp, bottom = end), content = content)

// ── The next step ────────────────────────────────────────────────────────────
@Composable
private fun Next(p: Video, d: Detail?, jobs: List<Job>, tab: String) {
    val store = store; val nav = LocalNav.current; val c = MaterialTheme.colorScheme; val job = p.work(jobs); val r = p.rendering(); val act = p.action
    val here = act?.type == "open" && Route(act.route).let { it[1] == p.id && it[2] == tab }
    val go = act != null && !here && job == null && r == null
    Card(shape = RoundedCornerShape(28.dp), color = if (go) c.primaryContainer else c.surfaceContainer, on = if (go) c.onPrimaryContainer else c.onSurface, pad = PaddingValues(18.dp), onClick = job?.let { j -> { nav.go("/jobs/${j.id}") } }) {
        val n = p.steps.indexOfFirst { it.current }
        if (p.steps.isNotEmpty()) {
            Row(Modifier.padding(bottom = 10.dp), horizontalArrangement = Arrangement.spacedBy(3.dp)) { p.steps.forEach { s -> Box(Modifier.weight(1f).height(6.dp).clip(CircleShape).background(if (s.done) LocalContentColor.current.copy(alpha = .75f) else if (s.current) c.primary else LocalContentColor.current.copy(alpha = .16f))) } }
            Text(if (n >= 0) "Step ${n + 1} of ${p.steps.size}: ${p.steps[n].label}" else p.stageName, style = MaterialTheme.typography.labelLarge)
        }
        if (r != null || job != null) {
            Text(if (r != null) p.renderName() else job!!.title, style = MaterialTheme.typography.titleLargeEmphasized)
            Dim(if (r != null) listOf(p.render?.text.orEmpty(), r).filter { it.isNotEmpty() }.joinToString(". ") else job!!.now())
            Going(if (r != null) p.render?.share else job!!.progress, Modifier.padding(top = 14.dp))
        } else {
            val stopped = p.stopped()
            Text(stopped ?: p.next.ifEmpty { "Nothing left to do" }, style = MaterialTheme.typography.titleLargeEmphasized, color = if (stopped != null && !go) c.error else LocalContentColor.current)
            val also = d?.meanwhile
            if (go || also != null || p.stage == 5) FlowRow(Modifier.padding(top = 12.dp), horizontalArrangement = Arrangement.spacedBy(4.dp), itemVerticalAlignment = Alignment.CenterVertically) {
                if (go) Btn(act!!.label, kind = Kind.Go) { store.run(act, p.shown, p.next) }
                @Composable fun quiet(t: String, f: () -> Unit) = TextButton(f, ButtonDefaults.shapes(), colors = ButtonDefaults.textButtonColors(contentColor = LocalContentColor.current)) { Text(t) }
                if (p.stage == 5) quiet("Skip B-roll") { store.skipBroll(p.id, p.shown, true) }
                also?.let { a -> quiet(a.label) { store.run(a, p.shown) } }
            }
        }
    }
}

/** What goes out to X, Substack and by mail once the video is public. */
@Composable
private fun Posts(id: String, d: Detail) {
    val posts = d.announcements.filter { it.state != "dismissed" }; if (posts.none { it.state != "sent" }) return
    val store = store; val scope = rememberCoroutineScope()
    fun call(a: Post, body: JsonObject) { scope.launch { if (store.tell("POST", "/api/announcements/${Store.enc(id)}/${a.channel}", body) != null) { store.video(id).load(); store.state.old() } } }
    Head("Tell people")
    posts.forEachIndexed { i, a ->
        val again = a.state == "failed"
        Card(Modifier.padding(bottom = 3.dp), part(i, posts.size)) {
            Text(a.label, style = MaterialTheme.typography.titleMedium)
            Text(
                when (a.state) { "waiting" -> "Waits until the video is public"; "pending" -> "Ready to send"; "sending" -> "Sending"; "sent" -> "Sent ${a.at?.let(Fmt::ago).orEmpty()}"; "failed" -> if (a.notPosted) "Didn't go out" else "May not have gone out"; else -> a.state } + if (a.error.isNullOrEmpty()) "" else ": ${a.error}",
                style = MaterialTheme.typography.bodyMedium, color = if (again) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (a.canSend || a.state in setOf("waiting", "pending", "failed")) Row(Modifier.align(Alignment.End)) {
                if (a.state in setOf("waiting", "pending", "failed")) Btn("Don't send", kind = Kind.Quiet) { call(a, buildJsonObject { put("action", "dismiss") }) }
                if (a.canSend) Btn(if (again) "Send again" else "Send") {
                    store.question.value = Question(
                        "Send to ${a.label}${if (again) " again" else ""}?", if (a.notPosted) "It didn't go out last time. This sends it right away." else if (again) "Look at ${a.label} first. It may already be out, and this would send it twice." else "This goes out right away.",
                        listOfNotNull(a.text?.takeIf { it.isNotEmpty() }), if (a.notPosted) "Send again" else if (again) "I looked, send it" else "Send now",
                    ) { call(a, buildJsonObject { put("action", "send"); if (again) put("checked", true) }) }
                }
            }
        }
    }
}

// ── Watch ────────────────────────────────────────────────────────────────────
@Composable
private fun Watch(id: String, p: Video, d: Detail, deck: Deck, full: Boolean, setFull: (Boolean) -> Unit, end: Dp, top: @Composable () -> Unit) {
    val nav = LocalNav.current; var which by rememberSaveable { mutableStateOf("") }
    val w = if (which == "raw" && d.media.raw != null || d.media.final == null) "raw" else "final"; val url = if (w == "raw") d.media.raw else d.media.final; val last = w == "final"
    val flags = remember(d.summary) { (d.summary?.review.orEmpty().map { "review" to it } + d.summary?.repetition.orEmpty().map { "repetition" to it }).sortedBy { it.second.start } }
    val spots = if (last) flags.map { (k, f) -> Spot(f.start, f.end, k, f.text) } else d.mistakes.map { Spot(it.time, null, "mistake", it.label) }
    LaunchedEffect(url) { deck.cuts = emptyList(); deck.show(url?.let { Film(it, (if (last) p.duration else d.rawDuration) ?: 0.0) }) }
    Column {
        if (url != null) Stage(deck, p.thumb, spots, emptyList(), null, full, setFull)
        Scroll(end) {
            if (d.media.final != null && d.media.raw != null) Ways(listOf("final" to "Edited video", "raw" to "Recording"), w, Modifier.padding(bottom = 12.dp)) { which = it }
            top()
            if (url == null) return@Scroll Nothing(R.drawable.i_film, "No video yet", "It shows here once you've recorded it.")
            val s = d.summary
            if (last) {
                Head("Worth a look", count = flags.size.takeIf { it > 0 })
                if (flags.isEmpty()) Dim(s?.reviewNote?.ifEmpty { null } ?: "No flags. It looks clean.", Modifier.padding(horizontal = 4.dp))
                flags.forEachIndexed { i, (k, f) -> FlagRow(Fmt.clock(f.start), k, f.text, words(f), part(i, flags.size), if (f.from != null && d.media.raw != null) ({
                    CutsDraft.add(id, d, Fmt.clock(f.from, true) to Fmt.clock(f.to, true)); nav.go(Store.route(id, "cuts"))
                }) else null) { deck.play((f.start - 1).coerceAtLeast(0.0)) } }
                listOfNotNull(s?.reviewNote?.takeIf { flags.isNotEmpty() }, s?.repetitionNote, s?.runtime?.let { r -> (r.contentOrNull?.toDoubleOrNull()?.let { Fmt.clock(it) } ?: r.contentOrNull)?.takeIf { it.isNotEmpty() }?.let { "Processing took $it" } }).filter { it.isNotEmpty() }.forEach { Dim(it, Modifier.padding(start = 4.dp, top = 8.dp), MaterialTheme.typography.bodySmall) }
            } else {
                Head("Marked mistakes", count = d.mistakes.size.takeIf { it > 0 })
                if (d.mistakes.isEmpty()) Dim("No mistakes were marked while recording.", Modifier.padding(horizontal = 4.dp))
                d.mistakes.forEachIndexed { i, m -> FlagRow(Fmt.clock(m.time), "mistake", m.label, "", part(i, d.mistakes.size), null) { deck.play((m.time - 8).coerceAtLeast(0.0)) } }
            }
        }
    }
}
private fun words(f: Flag) = when (f.kind) { "audio" -> "Sound"; "video" -> "Picture"; "cut" -> "Said twice, could go"; "tighten" -> "Said twice, could be shorter"; "check" -> "Might be a repeat"; else -> "Have a look" }

@Composable
fun Stage(deck: Deck, poster: String?, spots: List<Spot>, cuts: List<Range>, from: Double?, full: Boolean, setFull: (Boolean) -> Unit) {
    if (!full) Player(deck, poster, Modifier.fillMaxWidth().aspectRatio(16f / 9), spots, cuts, from) { setFull(true) } else Spacer(Modifier.fillMaxWidth().aspectRatio(16f / 9))
    if (full) FullScreen(deck, { setFull(false) }) { Player(deck, poster, Modifier.fillMaxSize(), spots, cuts, from, true) { setFull(false) } }
}

@Composable
fun FlagRow(time: String, kind: String, text: String, note: String, shape: Shape, cut: (() -> Unit)?, play: () -> Unit) {
    val h = LocalHue.current; val col = when (kind) { "mistake" -> h.mistake; "repetition" -> h.repeat; else -> h.sound }
    Card(Modifier.padding(bottom = 3.dp), shape, pad = PaddingValues(start = 12.dp, top = 10.dp, bottom = 10.dp, end = 6.dp), onClick = play) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Box(Modifier.size(4.dp, 36.dp).clip(CircleShape).background(col))
            Text(time, Modifier.widthIn(min = 44.dp), style = MaterialTheme.typography.titleMedium)
            Column(Modifier.weight(1f)) { if (text.isNotEmpty()) Text(text, style = MaterialTheme.typography.bodyMedium); if (note.isNotEmpty()) Dim(note, style = MaterialTheme.typography.bodySmall) }
            if (cut != null) IconBtn(R.drawable.i_cut, "Cut it out of the recording", tint = MaterialTheme.colorScheme.primary, onClick = cut)
            Ic(R.drawable.i_play, Modifier.padding(end = 8.dp).size(20.dp), MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

// ── Cuts ─────────────────────────────────────────────────────────────────────
/** Cuts he's working on, as he types them, until they're saved on the PC. They outlive the page, not the app. */
object CutsDraft {
    val all = mutableStateMapOf<String, List<Pair<String, String>>>()
    fun saved(d: Detail) = d.cuts.map { Fmt.clock(it.start, true) to Fmt.clock(it.end, true) }
    fun of(id: String, d: Detail) = all[id] ?: saved(d)
    fun set(id: String, d: Detail, l: List<Pair<String, String>>) { val s = l.sortedBy { Fmt.seconds(it.first) ?: 1e9 }; if (s == saved(d)) all.remove(id) else all[id] = s }
    fun add(id: String, d: Detail, c: Pair<String, String>) = set(id, d, of(id, d) + c)
    fun check(c: Pair<String, String>, length: Double): Result<Range> = runCatching {
        val a = Fmt.seconds(c.first); val b = Fmt.seconds(c.second); require(a != null && b != null) { "Type times like 2:05 or 1:02:05.5" }
        require(b > a) { "The end has to come after the start" }; require(length <= 0 || a <= length) { "That is after the recording ends" }; Range(a, b)
    }
}

@Composable
private fun Cuts(id: String, p: Video, d: Detail, deck: Deck, full: Boolean, setFull: (Boolean) -> Unit, end: Dp, top: @Composable () -> Unit) {
    val store = store; val scope = rememberCoroutineScope(); val raw = d.media.raw; val c = MaterialTheme.colorScheme
    val mine = CutsDraft.of(id, d); val length = d.rawDuration ?: 0.0; val read = mine.map { CutsDraft.check(it, length) }; val good = read.mapNotNull { it.getOrNull() }; val dirty = id in CutsDraft.all
    var from by rememberSaveable { mutableStateOf<Double?>(null) }; var skip by rememberSaveable { mutableStateOf(true) }; var edit by remember { mutableStateOf<Int?>(null) }; var busy by remember { mutableStateOf(false) }
    LaunchedEffect(raw) { deck.show(raw?.let { Film(it, length) }) }
    SideEffect { deck.cuts = if (skip) good else emptyList() }
    fun save(process: Boolean) {
        val go: () -> Unit = {
            scope.launch {
                busy = true
                val r = store.tell("PUT", "${Store.project(id)}/cuts", buildJsonObject { put("cuts", buildJsonArray { good.forEach { add(buildJsonObject { put("start", it.start); put("end", it.end) }) } }); put("process", process) })
                busy = false
                if (r != null) { store.video(id).patch { it.copy(cuts = good, hasCuts = true) }; CutsDraft.all.remove(id); store.say(if (process) "Cuts saved, processing started" else "Cuts saved", p.name, if (process) "/jobs" else ""); store.video(id).old(); store.state.old() }
            }
        }
        if (process && good.isEmpty() && d.hasMistakes) store.question.value = Question("Process without cuts?", "You marked mistakes in this recording. They would stay in the video.", yes = "Process anyway", then = go) else go()
    }
    Column {
        if (raw != null) Stage(deck, p.thumb, d.mistakes.map { Spot(it.time, null, "mistake", it.label) }, good, from, full, setFull)
        Scroll(end) {
            if (raw == null) { top(); return@Scroll Nothing(R.drawable.i_cut, "No recording to cut", if (d.raws.isNotEmpty()) "The recording is on the PC. You can cut it when the PC is connected." else "Cuts are made on the recording. File one from Videos first.") }
            // Finger-sized steps to find the exact spot
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                listOf(-5.0 to "−5", -1.0 to "−1", -.1 to "−0.1", .1 to "+0.1", 1.0 to "+1", 5.0 to "+5").forEach { (s, t) -> FilledTonalButton({ deck.pause(); deck.seek(deck.at + s) }, ButtonDefaults.shapes(), Modifier.weight(1f), contentPadding = PaddingValues(0.dp)) { Text(t, maxLines = 1) } }
            }
            Row(Modifier.fillMaxWidth().padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                val f = from
                if (f == null) Btn("Start a cut at ${Fmt.clock(deck.at, true)}", Modifier.weight(1f), Kind.Go, R.drawable.i_cut, big = true) { from = deck.at }
                else {
                    Btn("End it at ${Fmt.clock(deck.at, true)}", Modifier.weight(1f), Kind.Go, R.drawable.i_check, big = true, enabled = deck.at > f) { CutsDraft.add(id, d, Fmt.clock(f, true) to Fmt.clock(deck.at, true)); from = null }
                    Btn("Cancel", Modifier, Kind.Quiet, big = true) { from = null }
                }
            }
            if (from != null) Dim("The cut starts at ${Fmt.clock(from, true)}. Go to where it ends.", Modifier.padding(start = 4.dp, top = 6.dp))
            Spacer(Modifier.height(12.dp)); top()
            val total = good.sumOf { it.end - it.start }
            Head("Cuts", count = mine.size.takeIf { it > 0 }, note = if (total > 0) "${Fmt.clock(total)} removed" else "") { Btn("Type one", kind = Kind.Quiet) { CutsDraft.all[id] = mine + ("" to ""); edit = mine.size } }
            if (mine.isEmpty()) Dim("Nothing is cut yet. Play the recording and press the button where a mistake starts.", Modifier.padding(horizontal = 4.dp))
            mine.forEachIndexed { i, cut ->
                val r = read[i].getOrNull()
                Card(Modifier.padding(bottom = 3.dp), part(i, mine.size), pad = PaddingValues(start = 16.dp, top = 6.dp, bottom = 6.dp, end = 4.dp), onClick = { edit = i }) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text("${cut.first.ifEmpty { "?" }} to ${cut.second.ifEmpty { "?" }}", style = MaterialTheme.typography.titleMedium)
                            Text(r?.let { "%.1f s".format(java.util.Locale.US, it.end - it.start) } ?: read[i].exceptionOrNull()?.message.orEmpty(), color = if (r == null) c.error else c.onSurfaceVariant, style = MaterialTheme.typography.bodySmall)
                        }
                        if (r != null) IconBtn(R.drawable.i_play, "Play around it") { deck.play((r.start - 2).coerceAtLeast(0.0)) }
                        IconBtn(R.drawable.i_delete, "Remove this cut") { CutsDraft.set(id, d, mine.filterIndexed { n, _ -> n != i }) }
                    }
                }
            }
            Spacer(Modifier.height(10.dp)); Flip("Jump over the cuts", "While playing, as it will be in the video", skip, RoundedCornerShape(24.dp)) { skip = it }
            if (d.mistakes.isNotEmpty()) { Head("Marked mistakes", count = d.mistakes.size); d.mistakes.forEachIndexed { i, m -> FlagRow(Fmt.clock(m.time), "mistake", m.label, "", part(i, d.mistakes.size), null) { deck.play((m.time - 8).coerceAtLeast(0.0)) } } }
            Column(Modifier.padding(top = 20.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                val bad = read.any { it.isFailure }
                Dim(if (bad) "Fix the cut in red first." else if (dirty) "Not saved yet." else if (d.cutsDraft) "Saved. Processing waits until you start it." else "", style = MaterialTheme.typography.bodySmall)
                Btn("Save and process", Modifier.fillMaxWidth(), if (dirty || d.cutsDraft || !d.hasCuts) Kind.Go else Kind.Normal, big = true, enabled = !bad && !busy) { save(true) }
                Btn("Only save", Modifier.fillMaxWidth(), Kind.Quiet, enabled = !bad && dirty && !busy) { save(false) }
            }
        }
    }
    edit?.let { i -> mine.getOrNull(i)?.let { cut -> CutSheet(cut, length, deck, { edit = null; if (cut.first.isEmpty() && cut.second.isEmpty()) CutsDraft.set(id, d, mine.filterIndexed { n, _ -> n != i }) }) { new -> CutsDraft.set(id, d, mine.mapIndexed { n, x -> if (n == i) new else x }); edit = null } } }
}

@Composable
private fun CutSheet(cut: Pair<String, String>, length: Double, deck: Deck, close: () -> Unit, done: (Pair<String, String>) -> Unit) = Sheet(close) {
    var a by remember { mutableStateOf(cut.first) }; var b by remember { mutableStateOf(cut.second) }; val r = CutsDraft.check(a to b, length)
    Text("Cut", style = MaterialTheme.typography.headlineSmallEmphasized)
    @Composable fun side(label: String, v: String, set: (String) -> Unit) {
        TextField(v, set, Modifier.fillMaxWidth(), label = { Text(label) }, singleLine = true, shape = FieldShape, colors = fieldColors(), placeholder = { Text("2:05") })
        Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            listOf(-1.0 to "−1 s", -.1 to "−0.1", .1 to "+0.1", 1.0 to "+1 s").forEach { (s, t) -> FilledTonalButton({ Fmt.seconds(v)?.let { set(Fmt.clock((it + s).coerceAtLeast(0.0), true)) } }, ButtonDefaults.shapes(), Modifier.weight(1f), contentPadding = PaddingValues(0.dp)) { Text(t, maxLines = 1) } }
            FilledTonalButton({ set(Fmt.clock(deck.at, true)) }, ButtonDefaults.shapes(), Modifier.weight(1f), contentPadding = PaddingValues(0.dp)) { Text("Here", maxLines = 1) }
        }
    }
    side("Starts at", a) { a = it }; side("Ends at", b) { b = it }
    Text(r.fold({ "%.1f seconds go".format(java.util.Locale.US, it.end - it.start) }, { it.message.orEmpty() }), color = if (r.isFailure) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium)
    Btn("Done", Modifier.fillMaxWidth(), Kind.Go, big = true, enabled = r.isSuccess) { done(a to b) }
}

// ── Title and thumbnail ──────────────────────────────────────────────────────
/** What goes under the title: whether it's on YouTube, and since or from when. */
private fun published(p: Video): String {
    if (p.yt.isNullOrEmpty()) return "Not published yet"
    val at = Fmt.pubDate(p.scheduled); if (Fmt.future(at)) return "Goes public ${Fmt.whenIs(at)}"
    val on = p.scheduled?.ifEmpty { null } ?: p.uploaded; return if (on.isNullOrEmpty()) "Published" else "Published ${Fmt.day(on)}"
}
/** A picture's address with its file's time on it, so a new one under the same name shows at once. */
private fun Detail.fresh(url: String): String = if ('?' in url) url else files.find { url.substringAfterLast('/') == Store.enc(it.name) }?.let { "$url?v=${Store.enc(it.mtime.orEmpty())}" } ?: url

/** How it looks on YouTube. */
@Composable
fun YouTubeCard(title: String, thumb: String?, length: Double?, note: String) = Card(shape = RoundedCornerShape(28.dp), pad = PaddingValues(10.dp)) {
    Thumb(thumb, Modifier.fillMaxWidth().aspectRatio(16f / 9), length?.let { Fmt.clock(it) }.orEmpty(), 20, 960)
    Column(Modifier.padding(start = 8.dp, end = 8.dp, top = 12.dp, bottom = 8.dp)) { Text(title.ifEmpty { "No title yet" }, style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis); Dim(note, style = MaterialTheme.typography.bodySmall) }
}

@Composable
private fun Package(id: String, p: Video, d: Detail, end: Dp, top: @Composable () -> Unit) {
    val store = store; val scope = rememberCoroutineScope(); val context = LocalContext.current; val c = MaterialTheme.colorScheme
    val now = d.metadata.s("title").ifEmpty { p.title.orEmpty() }; val unsure = d.titleReviewed == false && now.isNotEmpty(); var own by rememberSaveable { mutableStateOf("") }; var look by remember { mutableStateOf<String?>(null) }; var sending by remember { mutableIntStateOf(0) }
    val had = d.metadata.a("previousTitles").mapNotNull { (it as? JsonPrimitive)?.contentOrNull }.reversed().filter { it != now }

    suspend fun put(title: String, reviewed: Boolean): Boolean {
        val r = store.tell("PATCH", "${Store.project(id)}/metadata", buildJsonObject { put("title", title); if (!reviewed) put("titleReviewed", false) }) ?: return false
        store.video(id).patch { it.copy(titleReviewed = reviewed, metadata = r.o("metadata") ?: it.metadata, brief = it.brief.copy(title = title)) }; store.video(id).load(); store.videos.old(); store.state.old(); return true
    }
    fun use(title: String) {
        val t = title.trim(); if (t.isEmpty()) return; val old = now
        scope.launch { if (put(t, true)) { if (own.trim() == t) own = ""; if (old.isEmpty() || old == t) store.say("Title set", t) else store.say("Title changed", "It was \"$old\"", undo = { store.scope.launch { if (put(old, !unsure)) store.say("Title put back", old) } }) } }
    }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(5)) { uris ->
        scope.launch {
            for (u in uris) {
                sending++
                val (bytes, type) = withContext(Dispatchers.IO) { runCatching { context.contentResolver.openInputStream(u)!!.use { it.readBytes() } }.getOrNull() to context.contentResolver.getType(u) }
                if (bytes == null || type !in setOf("image/png", "image/jpeg", "image/webp")) store.oops("Use a PNG, JPG or WebP picture")
                else try { store.link.put("${Store.project(id)}/thumbnail?name=${Store.enc("thumbnail." + type!!.substringAfter('/').replace("jpeg", "jpg"))}", bytes, type); store.say("Thumbnail added") } catch (e: Fail) { store.oops(e.message.orEmpty()) }
                sending--
            }
            store.video(id).load(); store.videos.old(); store.state.old()
        }
    }
    Scroll(end) {
        top(); Spacer(Modifier.height(12.dp))
        YouTubeCard(own.trim().ifEmpty { now }, d.fresh(d.upload.thumbnail?.ifEmpty { null } ?: p.thumb.orEmpty()), p.duration, published(p))
        Head("Thumbnail", count = d.thumbnails.size.takeIf { it > 1 })
        if (d.thumbnails.size > 1) LazyPictures(d.thumbnails.map { d.fresh("/media/${Store.enc(id)}/${Store.enc(it)}") }) { look = it }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Btn(if (sending > 0) "Sending" else "Add a picture", icon = R.drawable.i_photo_add, enabled = sending == 0) { pick.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) }
            Btn("Ask Claude for ideas", kind = Kind.Quiet, icon = R.drawable.i_robot) { scope.launch { store.start(buildJsonObject { put("type", "claude"); put("task", "thumbnail"); put("project", id); put("title", "Thumbnail ideas: ${p.name}") }) } }
        }
        Head("Title")
        TextField(own, { own = it.replace("\n", "") }, Modifier.fillMaxWidth(), label = { Text("Your own title") }, shape = FieldShape, colors = fieldColors(), maxLines = 4, isError = own.trim().length > 100, supportingText = { Text("${own.trim().length} of 100") })
        if (own.isNotBlank()) Btn("Use this title", Modifier.padding(top = 4.dp), Kind.Go, enabled = own.trim().length in 1..100) { use(own) }
        if (unsure) { Dim("Claude picked the title it has now. Keep it, or take another.", Modifier.padding(start = 4.dp, top = 8.dp, bottom = 8.dp)); Btn("Keep \"${now.take(40)}${if (now.length > 40) "…" else ""}\"", Modifier.fillMaxWidth(), Kind.Go) { use(now) } }
        val earlier = had.filter { h -> d.titles.none { it.title == h } }; val n = d.titles.size
        if (n > 0) Spacer(Modifier.height(12.dp))
        d.titles.forEachIndexed { i, t ->
            val on = t.title == now
            Card(Modifier.padding(bottom = 3.dp), part(i, n), if (on) c.secondaryContainer else c.surfaceContainer, if (on) c.onSecondaryContainer else c.onSurface, PaddingValues(14.dp), { if (!on || unsure) use(t.title) }) {
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                    if (on) Ic(R.drawable.i_check, Modifier.size(20.dp)) else Text(t.rank?.contentOrNull.orEmpty().removeSuffix(".0"), Modifier.width(20.dp), color = c.onSurfaceVariant, style = MaterialTheme.typography.titleMedium)
                    Column(Modifier.weight(1f)) { Text(t.title, style = MaterialTheme.typography.titleMedium); if (had.firstOrNull() == t.title) Dim("The one before", style = MaterialTheme.typography.bodySmall); if (t.title.length > 100) Text("Too long for YouTube", color = c.error, style = MaterialTheme.typography.bodySmall) }
                    t.total?.contentOrNull?.let { Text(it.removeSuffix(".0"), color = if (on) LocalContentColor.current else c.onSurfaceVariant, style = MaterialTheme.typography.labelLarge) }
                }
            }
        }
        if (earlier.isNotEmpty()) { Head("Titles it had"); earlier.forEachIndexed { i, t -> Card(Modifier.padding(bottom = 3.dp), part(i, earlier.size), pad = PaddingValues(14.dp), onClick = { use(t) }) { Text(t, style = MaterialTheme.typography.bodyLarge) } } }
    }
    look?.let { u -> Look(u) { look = null } }
}

@Composable
private fun LazyPictures(all: List<String>, open: (String) -> Unit) = LazyRow(Modifier.padding(bottom = 10.dp).bleed(16.dp), contentPadding = PaddingValues(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
    items(all.size) { i -> Thumb(all[i], Modifier.size(192.dp, 108.dp).clickable { open(all[i]) }, corner = 20) }
}
/** A picture from the PC over the whole screen. Pinch to come closer. */
@Composable
fun Look(url: String, close: () -> Unit) = Dialog(close, DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
    var zoom by remember { mutableFloatStateOf(1f) }; var at by remember { mutableStateOf(Offset.Zero) }
    val move = rememberTransformableState { _, z, pan, _ -> zoom = (zoom * z).coerceIn(1f, 6f); at = if (zoom == 1f) Offset.Zero else at + pan }
    Box(Modifier.fillMaxSize().background(Color.Black).clickable(onClick = close), contentAlignment = Alignment.Center) {
        Pic(url, Modifier.fillMaxSize().graphicsLayer { scaleX = zoom; scaleY = zoom; translationX = at.x; translationY = at.y }.transformable(move), 1100, ContentScale.Fit)
        IconBtn(R.drawable.i_close, "Close", Modifier.align(Alignment.TopEnd).statusBarsPadding().padding(8.dp), tint = Color.White, onClick = close)
    }
}

// ── Files ────────────────────────────────────────────────────────────────────
@Composable
private fun Files(id: String, d: Detail, end: Dp, top: @Composable () -> Unit) {
    var look by remember { mutableStateOf<String?>(null) }
    Scroll(end) {
        top(); Head("Files", count = d.files.size)
        d.files.forEachIndexed { i, f ->
            val picture = f.name.substringAfterLast('.').lowercase() in setOf("png", "jpg", "jpeg", "webp")
            Card(Modifier.padding(bottom = 3.dp), part(i, d.files.size), pad = PaddingValues(14.dp), onClick = if (picture) ({ look = d.fresh("/media/${Store.enc(id)}/${f.name.split('/').joinToString("/") { Store.enc(it) }}") }) else null) {
                Row(horizontalArrangement = Arrangement.spacedBy(14.dp), verticalAlignment = Alignment.CenterVertically) {
                    Ic(when { picture -> R.drawable.i_image; f.kind == "video" || f.name.endsWith(".mp4") -> R.drawable.i_film; f.kind == "folder" || f.kind == "dir" -> R.drawable.i_folder; else -> R.drawable.i_file }, tint = MaterialTheme.colorScheme.onSurfaceVariant)
                    Column(Modifier.weight(1f)) { Text(f.name, style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.MiddleEllipsis); Dim("${Fmt.size(f.size)}, ${Fmt.ago(f.mtime)}", style = MaterialTheme.typography.bodySmall) }
                }
            }
        }
    }
    look?.let { u -> Look(u) { look = null } }
}
