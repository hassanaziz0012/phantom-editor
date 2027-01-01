package me.hassandev.phantom.editor.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.Orientation
import androidx.compose.foundation.gestures.draggable
import androidx.compose.foundation.gestures.rememberDraggableState
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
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
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlin.math.abs
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import me.hassandev.phantom.editor.R
import me.hassandev.phantom.editor.data.Clip
import me.hassandev.phantom.editor.data.Fmt
import me.hassandev.phantom.editor.data.Range
import me.hassandev.phantom.editor.data.Store

private fun Clip.open(approve: Boolean) = if (approve) toApprove else toPick
/** What he decided, in his words on the button, or nothing. */
private fun Clip.said(approve: Boolean) = if (open(approve)) "" else if (approve) status.orEmpty() else decision.orEmpty()
private fun points(v: Double?) = v?.let { if (it % 1.0 == 0.0) "%.0f".format(it) else "$it" } ?: "–"

/** The open ones and those decided since this screen opened, so it doesn't jump. The video with the best clip comes first. */
private fun queue(all: List<Clip>, approve: Boolean, seen: Collection<String>): List<Clip> {
    val l = all.filter { it.open(approve) || it.key in seen }; val best = l.groupBy { it.project }.mapValues { (_, c) -> c.maxOf { it.score ?: 0.0 } }
    return l.sortedWith(compareByDescending<Clip> { best[it.project] }.thenBy { it.project }.thenBy { it.rank ?: 99.0 })
}

/** One thing he can take back. */
private class Back(val clip: Clip, val was: Map<String, String>)

@Composable
fun Shorts(approve: Boolean, asked: String) {
    val store = store; val nav = LocalNav.current; val data by store.clips.live(); val videos by store.videos.live(); val haptic = LocalHapticFeedback.current; val scope = rememberCoroutineScope()
    val seen = remember(approve) { mutableStateListOf<String>() }; val undo = remember { mutableStateListOf<Back>() }; var at by remember(approve, asked) { mutableStateOf(asked) }
    var list by remember { mutableStateOf(false) }; var more by remember { mutableStateOf(false) }; var batch by remember { mutableStateOf(false) }; var title by remember { mutableStateOf(false) }; var wide by remember { mutableStateOf(false) }
    val deck = rememberDeck(); var plays by remember { mutableStateOf(false) } // he started watching: the next one plays by itself
    val all = data?.clips.orEmpty(); val q = remember(all, approve, seen.toList()) { queue(all, approve, seen) }
    val clip = q.find { it.key == at || it.id == at && at.isNotEmpty() } ?: q.find { it.open(approve) }; val left = q.count { it.open(approve) }
    val ready = all.filter { if (approve) it.status == "Approved" else it.decision == "Selected" && it.candidate }
    val (yes, no) = if (approve) "Approve" to "Reject" else "Select" to "Discard"; val (yesIs, noIs) = if (approve) "Approved" to "Rejected" else "Selected" to "Discarded"

    LaunchedEffect(clip?.key) {
        wide = false
        deck.show(clip?.film()); if (clip != null) if (plays) deck.play() else deck.ready()
    }
    fun send(c: Clip, body: Map<String, String>): Back { val was = body.keys.associateWith { k -> when (k) { "decision" -> c.decision; "status" -> c.status; else -> c.title }.orEmpty() }; store.set(c, buildJsonObject { body.forEach { (k, v) -> put(k, v) } }); return Back(c, was) }
    fun decide(good: Boolean) {
        val c = clip ?: return; haptic.performHapticFeedback(if (good) HapticFeedbackType.Confirm else HapticFeedbackType.Reject)
        plays = deck.playing || plays; if (c.key !in seen) seen += c.key
        val i = q.indexOf(c); at = (q.drop(i + 1) + q.take(i)).find { it.open(approve) }?.key ?: c.key
        undo += send(c, mapOf((if (approve) "status" else "decision") to if (good) yesIs else noIs))
    }
    fun back() { val b = undo.removeLastOrNull() ?: return; at = b.clip.key; send(store.clips.data.value?.clips?.find { it.key == b.clip.key } ?: b.clip, b.was) }

    Page("Shorts", actions = {
        if (q.isNotEmpty()) { IconBtn(R.drawable.i_undo, "Undo", enabled = undo.isNotEmpty()) { back() }; IconBtn(R.drawable.i_list, "All of them") { list = true } }
        MainActions()
    }) { end ->
        val d = data ?: return@Page Missing(store.clips)
        Column(Modifier.fillMaxSize().padding(start = 16.dp, end = 16.dp, bottom = end - 12.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Ways(listOf("pick" to "Pick  ${all.count { it.toPick }}", "approve" to "Approve  ${all.count { it.toApprove }}"), if (approve) "approve" else "pick") { nav.go("/shorts/$it") }
            if (clip == null) Box(Modifier.weight(1f)) {
                Nothing(R.drawable.i_shorts, if (approve) "Nothing to approve" else "No clips to pick", if (approve) "Rendered Shorts come here before they go out." else "They show up when a video is up and its clips are planned.", Modifier.align(Alignment.Center))
            } else {
                val side = remember { Animatable(0f) }; val spring = MaterialTheme.motionScheme.defaultSpatialSpec<Float>(); val quick = MaterialTheme.motionScheme.fastEffectsSpec<Float>()
                BoxWithConstraints(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                    val far = constraints.maxWidth.toFloat()
                    fun throwIt(good: Boolean) { scope.launch { side.animateTo(if (good) far else -far, quick); decide(good); side.snapTo(0f) } }
                    val card = Modifier.fillMaxHeight().aspectRatio(9f / 16, true).widthIn(max = maxWidth)
                    Box(
                        card.graphicsLayer { translationX = side.value; rotationZ = side.value / far * 8f }.clip(RoundedCornerShape(32.dp)).background(Color.Black)
                            .draggable(rememberDraggableState { scope.launch { side.snapTo(side.value + it) } }, Orientation.Horizontal, onDragStopped = { v -> if (abs(side.value) > far * .28f || abs(v) > 1600 && v * side.value > 0) throwIt(side.value > 0) else side.animateTo(0f, spring) })
                            .clickable(remember { MutableInteractionSource() }, null) { plays = !deck.playing; deck.toggle() },
                    ) {
                        Picture(deck, videos?.projects?.find { it.id == clip.project }?.thumb, Modifier.fillMaxSize(), cover = !wide)
                        Overlay(clip, deck, wide, approve, { wide = it }, { title = true }) { more = true }
                        Verdict(yes, no, { (side.value / (far * .28f)).coerceIn(-1f, 1f) })
                        clip.said(approve).takeIf { it.isNotEmpty() }?.let { s -> val good = s == yesIs; val c = MaterialTheme.colorScheme; Text(s, Modifier.align(Alignment.TopCenter).padding(14.dp).clip(CircleShape).background(if (good) c.tertiaryContainer else c.surfaceContainerHighest).padding(horizontal = 14.dp, vertical = 6.dp), if (good) c.onTertiaryContainer else c.onSurface, style = MaterialTheme.typography.labelLarge) }
                    }
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Big(no, R.drawable.i_close, false, Modifier.weight(1f)) { decide(false) }
                    Big(yes, R.drawable.i_check, true, Modifier.weight(1.25f)) { decide(true) }
                }
                if (ready.isNotEmpty()) Btn(if (approve) "Schedule approved (${ready.size})" else "Render selected (${ready.size})", Modifier.fillMaxWidth(), if (left == 0) Kind.Go else Kind.Quiet, if (approve) R.drawable.i_calendar else R.drawable.i_film) { batch = true }
                else Dim(if (left > 0) "$left to go" + (if (d.saving > 0) ", saving ${d.saving} to the sheet" else "") else "All decided", Modifier.align(Alignment.CenterHorizontally), MaterialTheme.typography.labelMedium)
                d.error?.takeIf { it.isNotEmpty() }?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            }
            if (clip == null && ready.isNotEmpty()) Btn(if (approve) "Schedule approved (${ready.size})" else "Render selected (${ready.size})", Modifier.fillMaxWidth(), Kind.Go, big = true) { batch = true }
        }
    }
    if (list) Sheet({ list = false }) {
        Text(if (left > 0) "$left to go" else "All decided", style = MaterialTheme.typography.headlineSmallEmphasized)
        LazyColumn { itemsIndexed(q, key = { _, c -> c.key }) { i, c ->
            if (i == 0 || q[i - 1].project != c.project) Dim(c.project, Modifier.padding(start = 4.dp, top = 12.dp, bottom = 6.dp), MaterialTheme.typography.titleSmall)
            val on = c.key == clip?.key; val cs = MaterialTheme.colorScheme; val s = c.said(approve)
            Card(Modifier.padding(bottom = 3.dp), RoundedCornerShape(16.dp), if (on) cs.secondaryContainer else cs.surfaceContainerHigh, if (on) cs.onSecondaryContainer else cs.onSurface, PaddingValues(14.dp), { at = c.key; list = false }) {
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(points(c.score), Modifier.width(28.dp), style = MaterialTheme.typography.titleMediumEmphasized, color = cs.primary)
                    Column(Modifier.weight(1f)) { Text(c.name, style = MaterialTheme.typography.titleMedium, maxLines = 2, overflow = TextOverflow.Ellipsis); Dim(listOf(Fmt.clock(c.duration), s).filter { it.isNotEmpty() }.joinToString(" · "), style = MaterialTheme.typography.bodySmall) }
                    if (s.isNotEmpty()) Ic(if (s == yesIs) R.drawable.i_check else R.drawable.i_close, tint = if (s == yesIs) cs.tertiary else cs.onSurfaceVariant)
                }
            }
        } }
    }
    if (more && clip != null) Why(clip, { title = true }) { more = false }
    if (title && clip != null) TitleSheet(clip, { title = false }) { t -> title = false; if (t.isNotBlank() && t != clip.title) undo += send(clip, mapOf("title" to t.trim())) }
    if (batch) Batch(ready, approve) { batch = false }
}

/** A rendered Short has its own file. A pick has a small one cut out of the long video; until that's made, the long video plays from part to part. */
private fun Clip.film(): Film? = when {
    !media.isNullOrEmpty() -> Film("$media#$id", duration ?: 0.0)
    !preview.isNullOrEmpty() -> Film("$preview#$id", segments.sumOf { it.end - it.start }.takeIf { it > 0 } ?: duration ?: 0.0)
    !source.isNullOrEmpty() -> Film("$source#$id", duration ?: 0.0, segments.ifEmpty { listOf(Range(0.0, duration ?: 0.0)) })
    else -> null
}

@Composable
private fun Big(label: String, icon: Int, good: Boolean, modifier: Modifier, onClick: () -> Unit) {
    val c = MaterialTheme.colorScheme; val h = 72.dp
    Button(onClick, ButtonDefaults.shapes(RoundedCornerShape(36.dp), RoundedCornerShape(20.dp)), modifier.height(h), colors = if (good) ButtonDefaults.buttonColors() else ButtonDefaults.buttonColors(c.secondaryContainer, c.onSecondaryContainer), contentPadding = PaddingValues(horizontal = 12.dp)) {
        Ic(icon, Modifier.size(28.dp)); Spacer(Modifier.width(8.dp)); Text(label, style = MaterialTheme.typography.titleLargeEmphasized, maxLines = 1)
    }
}

/** What a swipe is about to do, growing with it. */
@Composable
fun BoxScope.Verdict(yes: String, no: String, side: () -> Float) {
    val c = MaterialTheme.colorScheme
    @Composable fun sign(good: Boolean) = Row(
        Modifier.align(if (good) Alignment.CenterStart else Alignment.CenterEnd).padding(20.dp).graphicsLayer { val v = (if (good) side() else -side()).coerceIn(0f, 1f); alpha = v; scaleX = .7f + .3f * v; scaleY = scaleX }
            .clip(RoundedCornerShape(24.dp)).background(if (good) c.primary else c.inverseSurface).padding(horizontal = 18.dp, vertical = 12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically,
    ) { val on = if (good) c.onPrimary else c.inverseOnSurface; Ic(if (good) R.drawable.i_check else R.drawable.i_close, tint = on); Text(if (good) yes else no, color = on, style = MaterialTheme.typography.titleLargeEmphasized) }
    sign(true); sign(false)
}

@Composable
private fun BoxScope.Overlay(c: Clip, deck: Deck, wide: Boolean, approve: Boolean, setWide: (Boolean) -> Unit, edit: () -> Unit, more: () -> Unit) {
    CompositionLocalProvider(LocalContentColor provides Color.White) {
        AnimatedVisibility(!deck.playing && deck.film != null, Modifier.align(Alignment.Center), enter = fadeIn(), exit = fadeOut()) { PlayButton(deck, 72) }
        if (deck.playing && deck.loading) LoadingIndicator(Modifier.align(Alignment.Center).size(64.dp), color = Color.White)
        if (deck.film == null) Text("The video for this Short is on the PC.", Modifier.align(Alignment.Center).padding(24.dp))
        deck.trouble?.let { Text(it, Modifier.align(Alignment.Center).padding(top = 120.dp, start = 24.dp, end = 24.dp), style = MaterialTheme.typography.bodyMedium) }
        Row(Modifier.align(Alignment.TopStart).padding(12.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            @Composable fun chip(t: String) = Text(t, Modifier.clip(CircleShape).background(Color(0x99000000)).padding(horizontal = 12.dp, vertical = 6.dp), style = MaterialTheme.typography.labelLarge)
            if (c.score != null) chip(points(c.score)); chip(Fmt.clock(if (deck.length > 0) deck.length else c.duration))
        }
        if (approve || !c.preview.isNullOrEmpty() || !c.source.isNullOrEmpty()) IconBtn(if (wide) R.drawable.i_shorts else R.drawable.i_wide, if (wide) "As a Short" else "The whole picture", Modifier.align(Alignment.TopEnd).padding(6.dp)) { setWide(!wide) }
        Column(Modifier.align(Alignment.BottomCenter).fillMaxWidth().background(Brush.verticalGradient(listOf(Color.Transparent, Color(0xD9000000)))).padding(start = 18.dp, end = 10.dp, top = 48.dp, bottom = 6.dp)) {
            Row(verticalAlignment = Alignment.Bottom) {
                Column(Modifier.weight(1f).clickable(onClickLabel = "Change the title", onClick = edit)) {
                    Text(c.title?.ifEmpty { null } ?: "No title yet", style = MaterialTheme.typography.titleLargeEmphasized, maxLines = 3, overflow = TextOverflow.Ellipsis)
                    Text(c.project, color = Color(0xCCFFFFFF), style = MaterialTheme.typography.bodySmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                IconBtn(R.drawable.i_info, "Why this clip", onClick = more)
            }
            if (!c.problem.isNullOrEmpty()) Text("The check found: ${c.problem}", Modifier.padding(top = 4.dp), Color(0xFFFFB4AB), style = MaterialTheme.typography.bodySmall)
            Timeline(deck, emptyList(), emptyList(), null, Modifier.padding(end = 8.dp))
        }
    }
}

@Composable
private fun Why(c: Clip, edit: () -> Unit, close: () -> Unit) = Sheet(close) {
    val cs = MaterialTheme.colorScheme
    Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) { Text(c.title?.ifEmpty { null } ?: "No title yet", Modifier.weight(1f), style = MaterialTheme.typography.headlineSmallEmphasized); IconBtn(R.drawable.i_edit, "Change the title") { close(); edit() } }
        if (!c.hook.isNullOrEmpty() && c.hook != c.title) Dim("\"${c.hook}\"", style = MaterialTheme.typography.bodyLarge)
        Row(horizontalArrangement = Arrangement.spacedBy(16.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.clip(RoundedCornerShape(24.dp)).background(cs.secondaryContainer).padding(horizontal = 20.dp, vertical = 14.dp), horizontalAlignment = Alignment.CenterHorizontally) { Text(points(c.score), color = cs.onSecondaryContainer, style = MaterialTheme.typography.displaySmallEmphasized); Text(c.verdict.orEmpty().ifEmpty { "score" }, color = cs.onSecondaryContainer, style = MaterialTheme.typography.labelMedium) }
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                listOf("hook" to "Hook", "alone" to "Stands alone", "payoff" to "Payoff", "pull" to "Pull").forEach { (k, n) -> c.scores[k]?.let { v ->
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) { Text(n, Modifier.width(92.dp), style = MaterialTheme.typography.bodyMedium); LinearProgressIndicator({ (v / if (v > 10) 100 else 10).toFloat().coerceAtMost(1f) }, Modifier.weight(1f).height(8.dp), cs.primary, cs.surfaceContainerHighest, drawStopIndicator = {}); Text(points(v), style = MaterialTheme.typography.labelLarge) }
                } }
            }
        }
        @Composable fun part(t: String, v: String?) { if (!v.isNullOrBlank()) Column { Text(t, style = MaterialTheme.typography.titleSmall); Dim(v) } }
        part("Why", c.reason); part("The idea", c.idea?.takeIf { it != c.title && it != c.reason }); part("What's said", c.transcript); part("From", listOf(c.project, c.times.orEmpty()).filter { it.isNotEmpty() }.joinToString("\n"))
    }
}

@Composable
private fun TitleSheet(c: Clip, close: () -> Unit, done: (String) -> Unit) = Sheet(close) {
    var t by rememberSaveable { mutableStateOf(c.title.orEmpty()) }; val focus = remember { FocusRequester() }
    Text("Title of this Short", style = MaterialTheme.typography.headlineSmallEmphasized)
    TextField(t, { t = it.replace("\n", "") }, Modifier.fillMaxWidth().focusRequester(focus), shape = FieldShape, colors = fieldColors(), maxLines = 4, supportingText = { Text("${t.trim().length} of 100") }, isError = t.trim().length > 100, keyboardOptions = KeyboardOptions(KeyboardCapitalization.Sentences, imeAction = ImeAction.Done), keyboardActions = KeyboardActions { done(t) })
    Btn("Save the title", Modifier.fillMaxWidth(), Kind.Go, big = true, enabled = t.trim().length in 1..100) { done(t) }
    LaunchedEffect(Unit) { focus.requestFocus() }
}

/** Renders what he picked, or uploads what he approved. */
@Composable
private fun Batch(clips: List<Clip>, post: Boolean, close: () -> Unit) = Sheet(close) {
    val store = store; val scope = rememberCoroutineScope(); var broll by remember { mutableStateOf(true) } // without it a Short gets the long video's B-roll, which is made for a wide picture
    val many = Fmt.plural(clips.size, "Short"); val by = clips.groupBy { it.project }
    Text(if (post) "Schedule $many on YouTube" else "Render $many", style = MaterialTheme.typography.headlineSmallEmphasized)
    Dim(if (post) "These upload now as private and go public one a day, in the next free slots." else "These get rendered on the PC. They come back here to approve.")
    LazyColumn(Modifier.weight(1f, false)) { by.forEach { (p, l) ->
        item { Text(p, Modifier.padding(top = 8.dp, bottom = 4.dp), style = MaterialTheme.typography.titleSmall) }
        itemsIndexed(l) { _, c -> Row(Modifier.padding(vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) { Dim(c.name, Modifier.weight(1f), lines = 2); Dim(Fmt.clock(c.duration)) } }
    } }
    if (!post) Flip("Make B-roll for them", "Claude makes it for the tall picture, which takes longer", broll, RoundedCornerShape(20.dp)) { broll = it }
    Btn(if (post) "Upload and schedule ${clips.size}" else "Start rendering", Modifier.fillMaxWidth(), Kind.Go, if (post) R.drawable.i_upload else R.drawable.i_film, big = true) {
        close()
        store.scope.launch {
            fun words(vararg w: String) = JsonArray(w.map(::JsonPrimitive))
            if (post) store.start(buildJsonObject { put("type", "command"); put("argv", words("shorts", "post", "yt", *by.keys.toTypedArray())); put("title", "Schedule $many on YouTube") })
            else by.keys.forEach { p -> store.start(if (broll) buildJsonObject { put("type", "claude"); put("task", "shorts_broll"); put("project", p); put("title", "Render Shorts with B-roll: $p") } else buildJsonObject { put("type", "command"); put("argv", words("shorts", "make", p, "--selected")); put("project", p); put("title", "Render Shorts: $p") }) }
        }
    }
}
