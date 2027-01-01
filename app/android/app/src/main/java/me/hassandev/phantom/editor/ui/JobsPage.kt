package me.hassandev.phantom.editor.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.put
import me.hassandev.phantom.editor.R
import me.hassandev.phantom.editor.data.Fmt
import me.hassandev.phantom.editor.data.Job
import me.hassandev.phantom.editor.data.Place
import me.hassandev.phantom.editor.data.Question
import me.hassandev.phantom.editor.data.Store
import me.hassandev.phantom.editor.data.b
import me.hassandev.phantom.editor.data.f
import me.hassandev.phantom.editor.data.o
import me.hassandev.phantom.editor.data.s
import me.hassandev.phantom.editor.net.Fail

fun word(s: String) = when (s) { "queued" -> "In line"; "waiting_pc" -> "Waiting for the PC"; "running" -> "Running"; "done" -> "Done"; "failed" -> "Failed"; "needs_answer" -> "Has a question"; "cancelled" -> "Stopped"; else -> s }

@Composable
private fun JobSign(j: Job, size: Dp = 48.dp) {
    val c = MaterialTheme.colorScheme
    val (i, bg, fg) = when (j.status) { "needs_answer" -> Triple(R.drawable.i_ask, LocalHue.current.hero, LocalHue.current.onHero); "failed" -> Triple(R.drawable.i_warn, c.errorContainer, c.onErrorContainer); "done" -> Triple(R.drawable.i_check, c.tertiaryContainer, c.onTertiaryContainer); "cancelled" -> Triple(R.drawable.i_stop, c.surfaceContainerHighest, c.onSurfaceVariant); else -> Triple(if (j.kind == "claude") R.drawable.i_robot else R.drawable.i_jobs, c.secondaryContainer, c.onSecondaryContainer) }
    Sign(i, size, bg, fg)
}

@Composable
fun JobsPage() {
    val store = store; val nav = LocalNav.current; val data by store.jobs.live(); var asking by rememberSaveable { mutableStateOf(false) }
    Page("Jobs", fab = { ExtendedFloatingActionButton(onClick = { asking = true }, icon = { Ic(R.drawable.i_robot, name = "Ask Claude") }, text = { Text("Ask Claude") }, containerColor = MaterialTheme.colorScheme.primaryContainer, contentColor = MaterialTheme.colorScheme.onPrimaryContainer) }) { end ->
        val all = data?.jobs ?: return@Page Missing(store.jobs); val order = listOf("running", "queued", "waiting_pc")
        val groups = listOf("Needs you" to all.filter { it.asks }, "Now" to all.filter { it.live }.sortedBy { order.indexOf(it.status) }, "Before" to all.filter { !it.live && !it.asks }.take(100)).filter { it.second.isNotEmpty() }
        if (groups.isEmpty()) return@Page Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { Nothing(R.drawable.i_jobs, "No jobs yet", "Editing, rendering and what you ask Claude shows up here.") }
        Pull({ store.jobs.load() }) {
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = end + 72.dp)) {
                groups.forEach { (name, l) ->
                    item(name) { Head(name, count = l.size) }
                    itemsIndexed(l, key = { _, j -> j.id }) { i, j ->
                        Card(Modifier.animateItem().padding(bottom = 3.dp), part(i, l.size), pad = PaddingValues(14.dp), onClick = { nav.go("/jobs/${j.id}") }) {
                            Row(horizontalArrangement = Arrangement.spacedBy(14.dp), verticalAlignment = Alignment.CenterVertically) {
                                JobSign(j, 44.dp)
                                Column(Modifier.weight(1f)) {
                                    Text(j.title, style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis)
                                    Dim(listOfNotNull(if (j.live) j.now() else word(j.status) + if (!j.finished.isNullOrEmpty()) " ${Fmt.ago(j.finished)}" else "", j.project?.takeIf { it.isNotEmpty() }).joinToString(" · "), style = MaterialTheme.typography.bodySmall, lines = 1)
                                }
                                if (j.status == "running" && j.progress != null) Text("${Math.round(j.progress * 100)}%", color = MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.titleMediumEmphasized)
                            }
                            if (j.status == "running") Going(j.progress, Modifier.padding(top = 12.dp))
                        }
                    }
                }
            }
        }
    }
    if (asking) AskClaude { asking = false }
}

@Composable
private fun AskClaude(close: () -> Unit) {
    val store = store; val nav = LocalNav.current; val scope = rememberCoroutineScope(); var t by rememberSaveable { mutableStateOf("") }; var busy by remember { mutableStateOf(false) }; val focus = remember { FocusRequester() }
    Sheet(close) {
        Text("Ask Claude", style = MaterialTheme.typography.headlineSmallEmphasized); Dim("It works on the PC, with your videos and Phantom's commands. If it has a question, that comes here.")
        TextField(t, { t = it }, Modifier.fillMaxWidth().focusRequester(focus), minLines = 4, maxLines = 10, shape = FieldShape, colors = fieldColors(), placeholder = { Text("What should it do?") }, keyboardOptions = KeyboardOptions(KeyboardCapitalization.Sentences))
        Btn(if (busy) "Starting" else "Start", Modifier.fillMaxWidth(), Kind.Go, R.drawable.i_send, enabled = t.isNotBlank() && !busy, big = true) { busy = true; scope.launch { val j = store.start(buildJsonObject { put("type", "claude"); put("task", "custom"); put("prompt", t.trim()) }, true); busy = false; if (j != null) { close(); nav.go("/jobs/${j.id}") } } }
        LaunchedEffect(Unit) { focus.requestFocus() }
    }
}

/** What a job printed. It's followed while the job runs; only the end is kept here. */
@Stable
private class Output(private val store: Store, private val id: String) {
    var text by mutableStateOf(""); private set
    var read by mutableStateOf(false); private set
    private var from = 0L; private var busy = false; private var again = false

    suspend fun pull() {
        if (busy) { again = true; return }; busy = true
        try {
            do {
                again = false; val d = try { store.link.ask("GET", "/api/jobs/$id/log?from=$from") } catch (_: Fail) { return }
                val next = d.f("next")?.toLong() ?: from; val new = d.s("text"); val more = new.length > 60_000 && next > from; from = next; if (new.isNotEmpty()) { val all = text + plain(new); text = if (all.length > KEEP) "…\n" + all.takeLast(KEEP).substringAfter('\n') else all }; read = true
            } while (more || again)
        } finally { busy = false }
    }
    /** All of it, from the file on the PC. */
    suspend fun whole(): String? = try {
        val all = StringBuilder(); var at = 0L; var short = 0
        while (true) { val d = store.link.ask("GET", "/api/jobs/$id/log?from=$at"); val next = d.f("next")?.toLong() ?: at; all.append(plain(d.s("text"))); short = if (next - at < 100_000) short + 1 else 0; if (d.b("done") || next <= at || short == 2) break; at = next }
        all.toString()
    } catch (e: Fail) { store.oops(e.message.orEmpty()); null }

    companion object { private const val KEEP = 30_000 }
}
private val CODES = Regex("\u001b\\[[^A-Za-z]*[A-Za-z]")
/** Without colours, and a line that was written over shows as it ended. */
fun plain(t: String): String = CODES.replace(t, "").replace("\r\n", "\n").split('\n').joinToString("\n") { l -> if ('\r' in l) l.trimEnd('\r').substringAfterLast('\r') else l }

@Composable
fun LogCard(j: Job) {
    val store = store; val out = remember(j.id) { Output(store, j.id) }; val scope = rememberCoroutineScope(); val context = LocalContext.current; val c = MaterialTheme.colorScheme
    LaunchedEffect(j.id, j.status, j.progress, j.doing) { out.pull() }
    LaunchedEffect(j.id, j.status) { while (j.status == "running") { delay(2_000); if (store.place.value is Place.On) out.pull() } }
    Head("What it says") { if (out.text.isNotEmpty()) IconBtn(R.drawable.i_copy, "Copy all of it") { scope.launch { out.whole()?.let { copy(context, it) } } } }
    val shown = remember(out.text) { out.text.trimEnd().lines().takeLast(300).joinToString("\n") }
    Box(Modifier.fillMaxWidth().clip(RoundedCornerShape(24.dp)).background(c.surfaceContainerLowest).padding(16.dp)) {
        if (shown.isEmpty()) Dim(if (!out.read) "Loading" else if (j.live) "No output yet." else "No output.")
        else SelectionContainer { Text(shown, Modifier.horizontalScroll(rememberScrollState()), c.onSurfaceVariant, style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace, fontSize = 11.5.sp, lineHeight = 17.sp)) }
    }
}

/** Claude's question, with a button for each answer it offers, and a place for his own words. */
@Composable
fun AnswerCard(j: Job) {
    val store = store; val scope = rememberCoroutineScope(); var t by rememberSaveable(j.id) { mutableStateOf("") }; var busy by remember { mutableStateOf(false) }; val h = LocalHue.current; val q = j.question.orEmpty().trim()
    fun send(x: String) { if (busy || x.isBlank()) return; busy = true; scope.launch { if (store.tell("POST", "/api/jobs/${j.id}/answer", buildJsonObject { put("text", x.trim()) }) != null) { t = ""; store.jobs.load(); store.state.old() }; busy = false } }
    val options = remember(q) { q.lines().mapNotNull { Regex("""^\s*(\d)[.)]\s+(.{1,90})$""").matchEntire(it)?.let { m -> m.groupValues[1] to m.groupValues[2].trim() } }.takeIf { it.size in 2..6 }.orEmpty() }
    Surface(shape = RoundedCornerShape(32.dp), color = h.hero, contentColor = h.onHero, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            val words = if (options.isEmpty()) q else q.lines().filterNot { l -> options.any { l.trim().startsWith(it.first) && it.second in l } }.joinToString("\n").trim()
            Text(words, style = if (words.length > 160) MaterialTheme.typography.titleMedium else MaterialTheme.typography.titleLargeEmphasized)
            options.forEach { (n, o) -> Surface({ send(n) }, Modifier.fillMaxWidth(), !busy, RoundedCornerShape(20.dp), h.onHero.copy(alpha = .12f), h.onHero) { Row(Modifier.padding(14.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) { Text(n, style = MaterialTheme.typography.titleMediumEmphasized); Text(o, style = MaterialTheme.typography.titleMedium) } } }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                TextField(t, { t = it }, Modifier.weight(1f), placeholder = { Text("Your answer") }, maxLines = 5, shape = RoundedCornerShape(24.dp), keyboardOptions = KeyboardOptions(KeyboardCapitalization.Sentences), colors = TextFieldDefaults.colors(focusedContainerColor = MaterialTheme.colorScheme.surface, unfocusedContainerColor = MaterialTheme.colorScheme.surface, focusedTextColor = MaterialTheme.colorScheme.onSurface, unfocusedTextColor = MaterialTheme.colorScheme.onSurface, focusedIndicatorColor = Color.Transparent, unfocusedIndicatorColor = Color.Transparent))
                FilledIconButton({ send(t) }, IconButtonDefaults.shapes(), Modifier.size(56.dp), !busy && t.isNotBlank(), IconButtonDefaults.filledIconButtonColors(h.onHero, h.hero, h.onHero.copy(alpha = .2f), h.onHero.copy(alpha = .5f))) { Ic(R.drawable.i_send, name = "Send") }
            }
        }
    }
}

@Composable
fun JobPage(id: String) {
    val store = store; val nav = LocalNav.current; val data by store.jobs.live(); val context = LocalContext.current; val scope = rememberCoroutineScope(); val state by store.state.live()
    val j = data?.jobs?.find { it.id == id } ?: state?.jobs?.find { it.id == id }
    fun act(what: String) { scope.launch { val r = store.tell("POST", "/api/jobs/$id/$what", JsonObject(emptyMap())) ?: return@launch; store.jobs.load(); store.state.old(); val new = r.s("id").ifEmpty { r.o("job").s("id") }; if (what == "retry" && new.isNotEmpty() && new != id) { nav.back(); nav.go("/jobs/$new") } } }
    Page("Job") { end ->
        if (j == null) { if (data == null) Missing(store.jobs) else Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { Nothing(R.drawable.i_jobs, "This job is gone", "It was removed, here or on the PC.") }; return@Page }
        val c = MaterialTheme.colorScheme; var command by remember { mutableStateOf(false) }
        Scroll(end) {
            Row(horizontalArrangement = Arrangement.spacedBy(16.dp), verticalAlignment = Alignment.CenterVertically) {
                JobSign(j, 64.dp)
                Column(Modifier.weight(1f)) {
                    Text(j.title, style = MaterialTheme.typography.headlineSmallEmphasized)
                    val took = Fmt.date(j.started)?.let { a -> Fmt.date(j.finished)?.let { b -> ", took ${Fmt.clock(java.time.Duration.between(a, b).seconds.toDouble())}" } }.orEmpty()
                    Dim(word(j.status) + (if (!j.finished.isNullOrEmpty()) " ${Fmt.ago(j.finished)}$took" else if (!j.started.isNullOrEmpty()) ", started ${Fmt.ago(j.started)}" else "") + if (j.machine.isNullOrEmpty()) "" else " on ${j.machine}")
                }
            }
            Spacer(Modifier.height(16.dp))
            if (j.asks && !j.question.isNullOrBlank()) AnswerCard(j)
            if (j.status == "running") Card(shape = RoundedCornerShape(28.dp), pad = PaddingValues(20.dp)) {
                Row { Text(j.doing?.ifEmpty { null } ?: "Working on it", Modifier.weight(1f), style = MaterialTheme.typography.titleMedium); j.progress?.let { Text("${Math.round(it * 100)}%", color = c.primary, style = MaterialTheme.typography.titleLargeEmphasized) } }
                Going(j.progress, Modifier.padding(top = 14.dp))
            }
            if (j.status == "failed") Card(shape = RoundedCornerShape(28.dp), color = c.errorContainer, on = c.onErrorContainer, pad = PaddingValues(20.dp)) { Text(j.error?.ifEmpty { null } ?: "It stopped with an error. What it says below tells why.", style = MaterialTheme.typography.bodyLarge) }
            else if (!j.result.isNullOrBlank()) Card(shape = RoundedCornerShape(28.dp), pad = PaddingValues(20.dp)) { SelectionContainer { Text(j.result.trim(), style = MaterialTheme.typography.bodyLarge) } }
            FlowRow(Modifier.padding(top = 12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (j.status == "failed" || j.status == "cancelled") Btn("Try again", kind = Kind.Go, icon = R.drawable.i_refresh) { act("retry") }
                if (!j.project.isNullOrEmpty()) Btn("See the video", icon = R.drawable.i_film) { nav.go(Store.route(j.project)) }
                if (j.live || j.asks) Btn("Stop", kind = Kind.Quiet, icon = R.drawable.i_stop) { store.question.value = Question("Stop this job?", "${j.title} stops right away. What it already made stays.", yes = "Stop it", no = "Keep going", danger = true) { act("cancel") } }
                else Btn("Remove", kind = Kind.Quiet, icon = R.drawable.i_delete) { scope.launch { if (store.tell("DELETE", "/api/jobs/$id") != null) { nav.back(); store.jobs.load(); store.state.old() } } }
            }
            LogCard(j)
            if (j.command.isNotEmpty()) { Btn(if (command) "Hide the command" else "Show the command", Modifier.padding(top = 4.dp), Kind.Quiet) { command = !command }; if (command) Text(j.command, Modifier.fillMaxWidth().clip(RoundedCornerShape(16.dp)).background(c.surfaceContainerLowest).padding(14.dp), c.onSurfaceVariant, style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace)) }
        }
    }
}
