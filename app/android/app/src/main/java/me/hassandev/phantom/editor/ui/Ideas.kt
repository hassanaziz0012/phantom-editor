package me.hassandev.phantom.editor.ui

import androidx.compose.animation.core.Animatable
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.Orientation
import androidx.compose.foundation.gestures.draggable
import androidx.compose.foundation.gestures.rememberDraggableState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlin.math.abs
import kotlinx.coroutines.launch
import me.hassandev.phantom.editor.R
import me.hassandev.phantom.editor.data.Idea
import me.hassandev.phantom.editor.data.Store

/** His own have no score: they come first, the newest on top. Then the best ones. */
private fun List<Idea>.sorted(): List<Idea> { val (own, others) = partition { it.own }; return own.reversed() + others.sortedByDescending { it.score ?: 0.0 } }
private fun Double.points() = if (this % 1.0 == 0.0) "%.0f".format(this) else "$this"

@Composable
fun Ideas() {
    val store = store; val data by store.ideas.live(); val asList by store.settings.ideasList.flow.collectAsStateWithLifecycle(); val shared by store.sharedIdea.collectAsStateWithLifecycle()
    var source by rememberSaveable { mutableStateOf("") }; var adding by rememberSaveable { mutableStateOf(false) }; var video by remember { mutableStateOf<Idea?>(null) }; var want by rememberSaveable { mutableStateOf("") }
    val undo = remember { mutableStateListOf<Idea>() } // each as it was before he decided
    LaunchedEffect(shared) { if (shared != null) adding = true }
    fun set(i: Idea, d: String, reason: String? = null) { undo += i; store.set(i, d, reason) }
    Page("Ideas", actions = {
        IconBtn(R.drawable.i_undo, "Undo", enabled = undo.isNotEmpty()) { undo.removeLastOrNull()?.let { store.set(it, it.decision.orEmpty(), it.reason.orEmpty()); want = it.id } }
        IconBtn(if (asList) R.drawable.i_deck else R.drawable.i_list, if (asList) "One at a time" else "As a list") { store.settings.ideasList.value = !asList }
        FilledTonalIconButton({ adding = true }, IconButtonDefaults.shapes()) { Ic(R.drawable.i_add, name = "Add an idea") }
        MainActions()
    }) { end ->
        val d = data ?: return@Page Missing(store.ideas)
        val kinds = remember(d) { d.ideas.groupingBy { it.kind.orEmpty() }.eachCount().toList().sortedByDescending { it.second } }; val mine = remember(d, source) { d.ideas.filter { source.isEmpty() || it.kind.orEmpty() == source.removePrefix("-") }.sorted() }
        Column(Modifier.fillMaxSize()) {
            if (kinds.size > 1) Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilterChip(source.isEmpty(), { source = "" }, { Text("All sources") }, shape = CircleShape)
                kinds.forEach { (k, _) -> val key = k.ifEmpty { "-" }; FilterChip(source == key, { source = if (source == key) "" else key }, { Text(Idea(kind = k).from) }, shape = CircleShape) }
            }
            d.error?.takeIf { it.isNotEmpty() }?.let { Text(it, Modifier.padding(horizontal = 20.dp, vertical = 4.dp), MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            if (asList) IdeaList(mine, end, ::set) { video = it } else Deck(mine.filter { it.open }, want, { want = it }, undo.lastOrNull()?.takeIf { u -> mine.any { it.id == u.id && it.decision == "Yes" } }, end, { video = it }, { adding = true }, ::set)
        }
    }
    if (adding) AddIdea({ adding = false; store.sharedIdea.value = null }) { i, make -> adding = false; store.sharedIdea.value = null; if (source.isNotEmpty() && source != i.kind) source = ""; want = i.id; if (make) video = i }
    video?.let { NewVideo(it) { video = null } }
}

@Composable
private fun Deck(open: List<Idea>, want: String, setWant: (String) -> Unit, last: Idea?, end: androidx.compose.ui.unit.Dp, make: (Idea) -> Unit, add: () -> Unit, set: (Idea, String, String?) -> Unit) {
    val n = open.indexOfFirst { it.id == want }.coerceAtLeast(0); val i = open.getOrNull(n); val haptic = LocalHapticFeedback.current; val scope = rememberCoroutineScope(); val context = LocalContext.current
    var reason by rememberSaveable { mutableStateOf("") }; var why by rememberSaveable { mutableStateOf(false) }
    if (i == null) return Box(Modifier.fillMaxSize().padding(bottom = end), contentAlignment = Alignment.Center) { Nothing(R.drawable.i_ideas, "No ideas to decide", "New ones come in by themselves. You can add your own.", button = "Add an idea", onClick = add) }
    fun decide(what: String) {
        haptic.performHapticFeedback(if (what == "No") HapticFeedbackType.Reject else HapticFeedbackType.Confirm)
        setWant((open.getOrNull(n + 1) ?: open.first()).id); set(i, what, reason.trim().ifEmpty { null }); reason = ""; why = false
    }
    Column(Modifier.fillMaxSize().padding(start = 16.dp, end = 16.dp, top = 8.dp, bottom = (end - 12.dp).coerceAtLeast(0.dp)), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        val side = remember { Animatable(0f) }; val spring = MaterialTheme.motionScheme.defaultSpatialSpec<Float>(); val quick = MaterialTheme.motionScheme.fastEffectsSpec<Float>(); val c = MaterialTheme.colorScheme
        BoxWithConstraints(Modifier.weight(1f).fillMaxWidth()) {
            val far = constraints.maxWidth.toFloat()
            fun throwIt(yes: Boolean) { scope.launch { side.animateTo(if (yes) far * 1.15f else -far * 1.15f, quick); decide(if (yes) "Yes" else "No"); side.snapTo(0f) } }
            open.getOrNull(n + 1)?.let { next -> IdeaCard(next, Modifier.fillMaxSize().padding(horizontal = 14.dp).graphicsLayer { val t = (abs(side.value) / (far * .5f)).coerceIn(0f, 1f); scaleX = .94f + .06f * t; scaleY = scaleX; alpha = .45f + .55f * t; translationY = 14.dp.toPx() * (1 - t) }, null) }
            Box(
                Modifier.fillMaxSize().padding(bottom = 14.dp).graphicsLayer { translationX = side.value; rotationZ = side.value / far * 9f }
                    .draggable(rememberDraggableState { scope.launch { side.snapTo(side.value + it) } }, Orientation.Horizontal, onDragStopped = { v -> if (abs(side.value) > far * .28f || abs(v) > 1600 && v * side.value > 0) throwIt(side.value > 0) else side.animateTo(0f, spring) }),
            ) {
                IdeaCard(i, Modifier.fillMaxSize(), "${n + 1} of ${open.size}") { openUrl(context, it) }
                Verdict("Yes", "No") { (side.value / (far * .28f)).coerceIn(-1f, 1f) }
            }
        }
        if (why) TextField(reason, { reason = it }, Modifier.fillMaxWidth(), label = { Text("Why, if you like") }, shape = FieldShape, colors = fieldColors(), singleLine = true, keyboardOptions = KeyboardOptions(KeyboardCapitalization.Sentences), trailingIcon = { IconBtn(R.drawable.i_close, "No reason") { reason = ""; why = false } })
        else Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Btn("Add a reason", kind = Kind.Quiet, icon = R.drawable.i_edit) { why = true }
            if (last != null) Btn("Make \"${last.idea.take(14).trim()}…\"", kind = Kind.Quiet, icon = R.drawable.i_film) { make(last) } else if (open.size > 1) Btn("Later", kind = Kind.Quiet, icon = R.drawable.i_right) { setWant(open[(n + 1) % open.size].id); reason = "" }
        }
        Row(Modifier.fillMaxWidth().height(76.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            val round = ButtonDefaults.shapes(RoundedCornerShape(38.dp), RoundedCornerShape(20.dp))
            @Composable fun key(t: String, icon: Int, w: Float, colors: ButtonColors) = Button({ decide(t) }, round, Modifier.weight(w).fillMaxHeight(), colors = colors, contentPadding = PaddingValues(4.dp)) { Ic(icon, Modifier.size(26.dp)); Spacer(Modifier.width(6.dp)); Text(t, style = MaterialTheme.typography.titleLargeEmphasized, maxLines = 1) }
            key("No", R.drawable.i_close, 1f, ButtonDefaults.buttonColors(c.secondaryContainer, c.onSecondaryContainer)); key("Maybe", R.drawable.i_maybe, 1.2f, ButtonDefaults.buttonColors(c.secondaryContainer, c.onSecondaryContainer)); key("Yes", R.drawable.i_check, 1.2f, ButtonDefaults.buttonColors())
        }
    }
}

@Composable
private fun IdeaCard(i: Idea, modifier: Modifier, count: String?, link: (String) -> Unit = {}) {
    val c = MaterialTheme.colorScheme
    Surface(modifier, RoundedCornerShape(36.dp), c.surfaceContainerHigh, c.onSurface) {
        Column(Modifier.padding(start = 22.dp, end = 22.dp, top = 18.dp, bottom = 14.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(i.from, Modifier.clip(CircleShape).background(if (i.own) c.tertiaryContainer else c.secondaryContainer).padding(horizontal = 12.dp, vertical = 6.dp), if (i.own) c.onTertiaryContainer else c.onSecondaryContainer, style = MaterialTheme.typography.labelLarge)
                i.score?.let { Text("Score ${it.points()}", style = MaterialTheme.typography.labelLarge) }
                Spacer(Modifier.weight(1f)); count?.let { Dim(it, style = MaterialTheme.typography.labelLarge) }
            }
            Column(Modifier.weight(1f).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically)) {
                Text(i.idea, Modifier.padding(top = 12.dp), style = if (i.idea.length > 400) MaterialTheme.typography.titleLarge else if (i.idea.length > 90) MaterialTheme.typography.headlineMediumEmphasized else MaterialTheme.typography.displaySmallEmphasized)
                if (i.said.isNotBlank()) Row(Modifier.height(IntrinsicSize.Min), horizontalArrangement = Arrangement.spacedBy(12.dp)) { Box(Modifier.width(4.dp).fillMaxHeight().clip(CircleShape).background(c.outlineVariant)); Dim(i.said, style = MaterialTheme.typography.bodyLarge) }
            }
            Row(Modifier.heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
                Dim(i.formats.joinToString(", "), Modifier.weight(1f), MaterialTheme.typography.labelLarge, 2)
                if (!i.url.isNullOrEmpty()) Btn("See it", kind = Kind.Quiet, icon = R.drawable.i_out) { link(i.url) }
            }
        }
    }
}

@Composable
private fun IdeaList(mine: List<Idea>, end: androidx.compose.ui.unit.Dp, set: (Idea, String, String?) -> Unit, make: (Idea) -> Unit) {
    var filter by rememberSaveable { mutableStateOf("") }; var q by rememberSaveable { mutableStateOf("") }; var open by rememberSaveable { mutableStateOf("") }; val words = q.lowercase().split(' ').filter { it.isNotEmpty() }; val context = LocalContext.current
    val hits = mine.filter { i -> (if (filter.isEmpty()) i.open else filter == "all" || i.decision == filter) && words.all { it in "${i.idea} ${i.source}".lowercase() } }
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = end)) {
        item { Find(q, "Search ideas") { q = it } }
        item { Ways(listOf("" to "Undecided ${mine.count { it.open }}", "Yes" to "Yes ${mine.count { it.decision == "Yes" }}", "Maybe" to "Maybe ${mine.count { it.decision == "Maybe" }}", "No" to "No ${mine.count { it.decision == "No" }}", "all" to "All"), filter, Modifier.padding(vertical = 12.dp), scroll = true) { filter = it } }
        if (hits.isEmpty()) item { Nothing(R.drawable.i_ideas, if (words.isEmpty()) "None here" else "No idea matches") }
        items(hits, key = { it.id }) { i ->
            val n = hits.indexOf(i); val on = open == i.id; val c = MaterialTheme.colorScheme
            Card(Modifier.animateItem().padding(bottom = 3.dp), part(n, hits.size), onClick = { open = if (on) "" else i.id }) {
                Row(horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                    if (i.own) Ic(R.drawable.i_ideas_fill, Modifier.size(24.dp), c.tertiary) else Text(i.score?.points() ?: "–", Modifier.width(24.dp), c.primary, style = MaterialTheme.typography.titleLargeEmphasized)
                    Column(Modifier.weight(1f)) {
                        Text(i.idea, style = MaterialTheme.typography.titleMedium, maxLines = if (on) Int.MAX_VALUE else 3, overflow = TextOverflow.Ellipsis)
                        Dim(listOf(i.from, i.decision.orEmpty()).filter { it.isNotEmpty() }.joinToString(" · "), style = MaterialTheme.typography.labelMedium)
                        if (on) { if (i.said.isNotBlank()) Dim(i.said, Modifier.padding(top = 8.dp)); if (!i.reason.isNullOrEmpty()) Dim("Your reason: ${i.reason}", Modifier.padding(top = 4.dp)) }
                    }
                }
                if (on) {
                    Ways(listOf("No" to "No", "Maybe" to "Maybe", "Yes" to "Yes"), i.decision.orEmpty(), Modifier.padding(top = 12.dp)) { set(i, if (i.decision == it) "" else it, null) }
                    Row(Modifier.padding(top = 4.dp)) { Btn("Make it a video", kind = Kind.Quiet, icon = R.drawable.i_film) { make(i) }; if (!i.url.isNullOrEmpty()) Btn("See it", kind = Kind.Quiet, icon = R.drawable.i_out) { openUrl(context, i.url) } }
                }
            }
        }
    }
}

/** His own idea. What he typed and didn't add is still there the next time. */
@Composable
private fun AddIdea(close: () -> Unit, done: (Idea, Boolean) -> Unit) {
    val store = store; val scope = rememberCoroutineScope(); val focus = remember { FocusRequester() }; var error by remember { mutableStateOf("") }; var busy by remember { mutableStateOf(false) }; val shared = remember { store.sharedIdea.value }
    var idea by remember { mutableStateOf(shared ?: Unsent.idea) }; var note by remember { mutableStateOf(if (shared != null) "" else Unsent.note) }
    fun add(make: Boolean) {
        if (idea.isBlank()) { error = "Write the idea first."; return }; if (busy) return; busy = true
        scope.launch { store.add(idea.trim(), note.trim(), make).fold({ if (shared == null) { Unsent.idea = ""; Unsent.note = "" }; done(it, make) }) { error = it.message.orEmpty() }; busy = false }
    }
    Sheet(close) {
        Text("Add an idea", style = MaterialTheme.typography.headlineSmallEmphasized)
        TextField(idea, { idea = it; error = ""; if (shared == null) Unsent.idea = it }, Modifier.fillMaxWidth().focusRequester(focus), label = { Text("The idea") }, minLines = 3, maxLines = 8, shape = FieldShape, colors = fieldColors(), isError = error.isNotEmpty(), supportingText = if (error.isEmpty()) null else ({ Text(error) }), keyboardOptions = KeyboardOptions(KeyboardCapitalization.Sentences))
        TextField(note, { note = it; if (shared == null) Unsent.note = it }, Modifier.fillMaxWidth(), label = { Text("Notes, links") }, maxLines = 5, shape = FieldShape, colors = fieldColors(), keyboardOptions = KeyboardOptions(KeyboardCapitalization.Sentences))
        Btn(if (busy) "Adding" else "Add it", Modifier.fillMaxWidth(), Kind.Go, big = true, enabled = !busy) { add(false) }
        Btn("Add it and make the video", Modifier.fillMaxWidth(), Kind.Quiet, R.drawable.i_film, enabled = !busy) { add(true) }
        LaunchedEffect(Unit) { focus.requestFocus() }
    }
}
private object Unsent { var idea = ""; var note = "" }
