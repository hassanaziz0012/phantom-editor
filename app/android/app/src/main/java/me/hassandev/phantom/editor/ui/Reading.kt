package me.hassandev.phantom.editor.ui

import android.view.WindowManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.animateScrollBy
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlin.math.abs
import kotlin.math.ceil
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import me.hassandev.phantom.editor.R
import me.hassandev.phantom.editor.data.Fmt
import me.hassandev.phantom.editor.data.Line
import me.hassandev.phantom.editor.data.Script

@Composable
fun Reading(id: String) {
    val store = store; val box = remember(id) { store.video(id) }; val d by box.live(); val drafts by store.drafts.flow.collectAsStateWithLifecycle()
    val text = (drafts[id to "outline"]?.value as? JsonPrimitive)?.contentOrNull ?: d?.outline
    if (text == null) Page("Outline") { if (d == null) Missing(box) else Nothing(R.drawable.i_read, "No outline yet") } else Reader(text)
}

/** Any text file from the phone, for videos that have no folder on the PC. */
@Composable
fun OwnOutline() {
    val context = LocalContext.current; val scope = rememberCoroutineScope(); val store = store; val nav = LocalNav.current; var text by rememberSaveable { mutableStateOf<String?>(null) }; var asked by rememberSaveable { mutableStateOf(false) }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { u ->
        if (u == null) { if (text == null) nav.back(); return@rememberLauncherForActivityResult }
        scope.launch {
            val t = withContext(Dispatchers.IO) { runCatching { context.contentResolver.openInputStream(u)!!.use { it.readNBytes(1 shl 20) }.decodeToString() }.getOrNull() }
            if (t == null || '\u0000' in t) { store.oops("That file has no text to read. Pick a Markdown or text file."); nav.back() } else text = t
        }
    }
    LaunchedEffect(Unit) { if (!asked) { asked = true; pick.launch(arrayOf("text/*", "application/octet-stream")) } }
    text?.let { Reader(it) } ?: Box(Modifier.fillMaxSize())
}

/**
 * The words alone, over the whole screen: the line he's on lit up and always at the same height, near the camera. Tap for the next one,
 * at the left edge for the one before, or scroll with a finger.
 */
@Composable
fun Reader(text: String) {
    val store = store; val nav = LocalNav.current; val lines = remember(text) { Script.lines(text) }; val first = lines.indexOfFirst { it.kind != Line.Kind.Heading }.coerceAtLeast(0)
    if (lines.isEmpty()) return Page("Outline") { Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { Nothing(R.drawable.i_read, "Nothing to read yet", "Write the outline first.", button = "Back") { nav.back() } } }
    val size by store.settings.readSize.flow.collectAsStateWithLifecycle(); val focus by store.settings.readFocus.flow.collectAsStateWithLifecycle(); val scope = rememberCoroutineScope(); val list = rememberLazyListState(); var at by rememberSaveable { mutableIntStateOf(first) }
    var bar by remember { mutableStateOf(true) }; var touched by remember { mutableIntStateOf(0) }; val c = MaterialTheme.colorScheme; val hero = LocalHue.current.hero; val move = MaterialTheme.motionScheme.slowSpatialSpec<Float>()
    LaunchedEffect(touched) { bar = true; delay(3_000); bar = false }
    KeepOn()
    BoxWithConstraints(Modifier.fillMaxSize().background(c.surface)) {
        val height = constraints.maxHeight; val line = (height * .28f).toInt(); val density = LocalDensity.current
        // Whatever comes to his height is the line he's on, also when he scrolls
        val near by remember { derivedStateOf { list.layoutInfo.visibleItemsInfo.filter { lines[it.index].kind != Line.Kind.Heading }.minByOrNull { abs(it.offset) }?.index ?: first } }
        LaunchedEffect(list.isScrollInProgress) { if (!list.isScrollInProgress) at = near }
        fun go(to: Int) { val t = to.coerceIn(first, lines.lastIndex); at = t; scope.launch { val seen = list.layoutInfo.visibleItemsInfo.find { it.index == t }; if (seen != null) list.animateScrollBy(seen.offset.toFloat(), move) else list.animateScrollToItem(t) } }
        fun step(by: Int) { var n = at + by; while (n in lines.indices && lines[n].kind == Line.Kind.Heading) n += by; if (n in first..lines.lastIndex) go(n) }
        LaunchedEffect(Unit) { list.scrollToItem(at) }
        val now = if (list.isScrollInProgress) near else at
        LazyColumn(
            Modifier.fillMaxSize().sides({ touched++; step(-1) }, { step(1) }, { touched++ }), list,
            contentPadding = PaddingValues(start = 26.dp, end = 20.dp, top = with(density) { line.toDp() }, bottom = with(density) { (height * .7f).toInt().toDp() }),
        ) {
            itemsIndexed(lines) { i, l ->
                val on = !focus || i == now; val color by animateColorAsState((if (l.kind == Line.Kind.Heading) c.primary else c.onSurface).copy(alpha = if (on || l.kind == Line.Kind.Heading && focus) (if (on) 1f else .6f) else .34f), MaterialTheme.motionScheme.defaultEffectsSpec(), label = "line")
                val px = 32.sp * size
                Row(Modifier.fillMaxWidth().padding(top = if (i == 0) 0.dp else if (l.near) 10.dp else 26.dp, start = (l.deep * 14).dp).drawBehind { if (focus && i == now && l.said) drawLine(hero, Offset(-14.dp.toPx() - (l.deep * 14).dp.toPx(), 6.dp.toPx()), Offset(-14.dp.toPx() - (l.deep * 14).dp.toPx(), this.size.height - 6.dp.toPx()), 5.dp.toPx(), androidx.compose.ui.graphics.StrokeCap.Round) }) {
                    when (l.kind) {
                        Line.Kind.Heading -> Text(l.text, color = color, fontSize = px * .62f, lineHeight = px * .76f, fontWeight = FontWeight.W800, style = MaterialTheme.typography.titleLarge)
                        Line.Kind.Marker -> Text(l.text, Modifier.clip(RoundedCornerShape(20.dp)).background(c.primaryContainer.copy(alpha = if (on) 1f else .5f)).padding(horizontal = 18.dp, vertical = 12.dp), c.onPrimaryContainer, fontSize = px * .62f, lineHeight = px * .76f, fontWeight = FontWeight.W800, style = MaterialTheme.typography.titleLarge)
                        else -> {
                            if (l.lead.isNotEmpty()) Text(l.lead, Modifier.padding(end = 12.dp), color, fontSize = px, lineHeight = px * 1.18f, fontWeight = FontWeight.W800, style = MaterialTheme.typography.titleLarge)
                            Text(l.text, Modifier.weight(1f), color, fontSize = px, lineHeight = px * 1.18f, fontWeight = FontWeight.W600, style = MaterialTheme.typography.titleLarge)
                        }
                    }
                }
            }
        }
        val all = remember(lines) { lines.sumOf { if (it.said) it.count else 0 } }; val left = lines.drop(now).sumOf { if (it.said) it.count else 0 }; val done = if (now >= lines.lastIndex) 1f else 1 - left.toFloat() / all.coerceAtLeast(1)
        Box(Modifier.fillMaxWidth(done).height(5.dp).background(c.primary))
        AnimatedVisibility(bar, Modifier.align(Alignment.BottomCenter), enter = fadeIn(), exit = fadeOut()) {
            Surface(Modifier.navigationBarsPadding().padding(16.dp), CircleShape, c.surfaceContainerHigh, shadowElevation = 3.dp) {
                Row(Modifier.padding(horizontal = 8.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconBtn(R.drawable.i_close, "Close") { nav.back() }
                    Text(ceil(left / 150f).toInt().let { if (it == 0 || done == 1f) "Done" else "About ${Fmt.plural(it, "minute")} left" }, Modifier.padding(horizontal = 8.dp).widthIn(min = 110.dp), style = MaterialTheme.typography.labelLarge)
                    IconBtn(R.drawable.i_smaller, "Smaller words") { touched++; store.settings.readSize.value = (size - .1f).coerceAtLeast(.5f) }
                    IconBtn(R.drawable.i_bigger, "Bigger words") { touched++; store.settings.readSize.value = (size + .1f).coerceAtMost(3f) }
                    IconBtn(R.drawable.i_light, if (focus) "Light up every line" else "Light up one line", tint = if (focus) c.primary else c.onSurfaceVariant) { touched++; store.settings.readFocus.value = !focus }
                }
            }
        }
    }
}

/** A tap at the left goes back a line, in the middle and at the right on. Any tap at the bottom brings the buttons. */
private fun Modifier.sides(back: () -> Unit, next: () -> Unit, bar: () -> Unit) = composed {
    val b by rememberUpdatedState(back); val n by rememberUpdatedState(next); val s by rememberUpdatedState(bar)
    pointerInput(Unit) { detectTapGestures { o -> if (o.y > size.height * .82f) s() else if (o.x < size.width * .25f) b() else n() } }
}

/** The screen stays on, without the phone's own bars, as long as this is shown. */
@Composable
fun KeepOn() {
    val a = LocalContext.current.activity()
    DisposableEffect(Unit) {
        val w = a?.window; w?.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON); val bars = w?.let { WindowCompat.getInsetsController(it, it.decorView) }
        bars?.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE; bars?.hide(WindowInsetsCompat.Type.systemBars())
        onDispose { w?.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON); bars?.show(WindowInsetsCompat.Type.systemBars()) }
    }
}
