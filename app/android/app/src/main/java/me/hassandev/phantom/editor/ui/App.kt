package me.hassandev.phantom.editor.ui

import android.content.Intent
import android.net.Uri
import androidx.activity.compose.PredictiveBackHandler
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.ContentTransform
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.scaleIn
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.slideOutVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.runtime.snapshots.SnapshotStateList
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import me.hassandev.phantom.editor.R
import me.hassandev.phantom.editor.data.Counts
import me.hassandev.phantom.editor.data.Fmt
import me.hassandev.phantom.editor.data.Place
import me.hassandev.phantom.editor.data.Store
import me.hassandev.phantom.editor.data.o

// ── Where he is ──────────────────────────────────────────────────────────────
/** The same addresses as in the window on the PC: /videos, /video/<name>/cuts, /jobs/<id>. */
class Route(val path: String) {
    private val parts = path.trim('/', '#').substringBefore('?').split('/').filter { it.isNotEmpty() }.map(Uri::decode)
    operator fun get(i: Int) = parts.getOrElse(i) { "" }
    val page = this[0].ifEmpty { "today" }
    val tab get() = TABS.any { it.key == page } && !(page == "videos" && this[1] == "sort")
}
private class Tab(val key: String, val label: String, val icon: Int, val on: Int, val count: (Counts) -> Int)
private val TABS = listOf(
    Tab("today", "Today", R.drawable.i_today, R.drawable.i_today_fill) { it.today }, Tab("videos", "Videos", R.drawable.i_videos, R.drawable.i_videos_fill) { it.videos },
    Tab("shorts", "Shorts", R.drawable.i_shorts, R.drawable.i_shorts_fill) { it.shorts }, Tab("ideas", "Ideas", R.drawable.i_ideas, R.drawable.i_ideas_fill) { it.ideas },
    Tab("channel", "Channel", R.drawable.i_channel, R.drawable.i_channel_fill) { 0 },
)

data class Stop(val id: Int, val path: String) { val route by lazy { Route(path) } }

class Nav(val stops: SnapshotStateList<Stop>) {
    val at get() = stops.last()
    var forward by mutableStateOf(true)
    private fun next() = (stops.maxOfOrNull { it.id } ?: 0) + 1

    fun go(path: String) {
        val to = Route(path); val now = at.route
        if (path == at.path) return
        forward = true
        when {
            // One of the tabs: back from there goes to Today
            to.tab -> if (now.page == to.page && now.tab) swap(path) else {
                while (stops.size > 1) stops.removeAt(stops.lastIndex)
                if (to.page != "today") stops += Stop(next(), path) else if (stops[0].path != path) stops[0] = stops[0].copy(path = path)
            }
            to.page == "video" && now.page == "video" && to[1] == now[1] && to[2] !in ALONE && now[2] !in ALONE -> swap(path)
            else -> stops += Stop(next(), path)
        }
    }
    private fun swap(path: String) { stops[stops.lastIndex] = at.copy(path = path) }
    fun back(): Boolean { if (stops.size < 2) return false; forward = false; stops.removeAt(stops.lastIndex); return true }

    companion object { private val ALONE = setOf("upload", "read", "write") } // pages of a video that stand alone
}
val LocalNav = staticCompositionLocalOf<Nav> { error("No way around") }
/** What's under the end of a page: the bar with the tabs, or the phone's own. */
val LocalBottom = compositionLocalOf { 0.dp }

@Composable
fun rememberNav(start: String): Nav {
    val stops = rememberSaveable(saver = listSaver(save = { l: SnapshotStateList<Stop> -> l.map { "${it.id} ${it.path}" } }, restore = { l -> l.map { Stop(it.substringBefore(' ').toInt(), it.substringAfter(' ')) }.toMutableStateList() })) {
        mutableStateListOf(Stop(0, "/today")).also { if (start != "/today") it += Stop(1, start) }
    }
    return remember(stops) { Nav(stops) }
}

// ── The frame ────────────────────────────────────────────────────────────────
@Composable
fun App(store: Store, start: String = "/today") {
    val pc by store.pc.collectAsStateWithLifecycle()
    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.surface) {
        AnimatedContent(pc == null, label = "paired", transitionSpec = { fadeIn() togetherWith fadeOut() }) { if (it) Pairing() else Frame(store, start) }
    }
}

@Composable
private fun Frame(store: Store, start: String) {
    val nav = rememberNav(start); val snack = remember { SnackbarHostState() }; val keep = rememberSaveableStateHolder()
    LaunchedEffect(Unit) { for (r in store.goes) nav.go(r) }
    LaunchedEffect(Unit) {
        for (s in store.says) {
            snack.currentSnackbarData?.dismiss()
            val label = if (s.undo != null) "Undo" else if (s.route.isNotEmpty() && s.route != nav.at.path) "See" else null
            val shown = Words(s.title, s.body, s.error, label)
            launch { if (snack.showSnackbar(shown) == SnackbarResult.ActionPerformed) if (s.undo != null) s.undo.invoke() else nav.go(s.route) }
        }
    }
    val live = nav.stops.map { it.id }; var known by remember { mutableStateOf(live) }
    LaunchedEffect(live) { known.filter { it !in live }.forEach { keep.removeState(it) }; known = live }

    var pull by remember { mutableFloatStateOf(0f) } // how far he has swiped to go back
    PredictiveBackHandler(nav.stops.size > 1) { moves -> try { moves.collect { pull = it.progress }; nav.back() } catch (_: CancellationException) { } finally { pull = 0f } }

    val under = WindowInsets.navigationBars.asPaddingValues().calculateBottomPadding()
    val move = MaterialTheme.motionScheme.defaultSpatialSpec<androidx.compose.ui.unit.IntOffset>(); val size = MaterialTheme.motionScheme.defaultSpatialSpec<Float>(); val fade = MaterialTheme.motionScheme.defaultEffectsSpec<Float>(); val quick = MaterialTheme.motionScheme.fastEffectsSpec<Float>()
    CompositionLocalProvider(LocalNav provides nav) {
        Box(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.surfaceContainerLowest)) {
            AnimatedContent(
                nav.at, Modifier.fillMaxSize(), contentKey = { it.id }, label = "page",
                transitionSpec = {
                    if (initialState.route.tab && targetState.route.tab) ContentTransform(fadeIn(fade) + scaleIn(size, .97f), fadeOut(quick))
                    else if (nav.forward) (slideInHorizontally(move) { it / 6 } + fadeIn(fade)) togetherWith (slideOutHorizontally(move) { -it / 10 } + fadeOut(quick))
                    else (slideInHorizontally(move) { -it / 10 } + fadeIn(fade)) togetherWith (slideOutHorizontally(move) { it / 6 } + fadeOut(quick))
                },
            ) { stop ->
                val here = stop.id == nav.at.id
                Surface(Modifier.fillMaxSize().graphicsLayer { if (here && pull > 0) { val s = 1 - .1f * pull; scaleX = s; scaleY = s; clip = true; shape = RoundedCornerShape((28 * pull).dp) } }, color = MaterialTheme.colorScheme.surface) {
                    keep.SaveableStateProvider(stop.id) {
                        CompositionLocalProvider(LocalBottom provides under + if (stop.route.tab) 64.dp else 0.dp) { Screen(stop.route) }
                    }
                }
            }
            AnimatedVisibility(nav.at.route.tab && !WindowInsets.isImeVisible, Modifier.align(Alignment.BottomCenter), enter = slideInVertically(move) { it }, exit = slideOutVertically(move) { it }) { Tabs(nav) }
            SnackbarHost(snack, Modifier.align(Alignment.BottomCenter).imePadding().padding(bottom = if (WindowInsets.isImeVisible) 0.dp else under + if (nav.at.route.tab) 64.dp else 0.dp)) { Said(it) }
            Ask(store)
        }
    }
}

@Composable
private fun Screen(r: Route) {
    when (r.page) {
        "today" -> Today()
        "videos" -> if (r[1] == "sort") Sorting() else Videos()
        "video" -> when (r[2]) { "upload" -> Uploading(r[1]); "read" -> Reading(r[1]); else -> VideoPage(r[1], r[2]) }
        "shorts" -> Shorts(r[1] == "approve", r[2])
        "ideas" -> Ideas()
        "channel" -> ChannelPage()
        "jobs" -> if (r[1].isEmpty()) JobsPage() else JobPage(r[1])
        "commands" -> CommandsPage()
        "settings" -> SettingsPage()
        "outline" -> OwnOutline()
        else -> Today()
    }
}

@Composable
private fun Tabs(nav: Nav) {
    val state by store.state.live()
    ShortNavigationBar(containerColor = MaterialTheme.colorScheme.surfaceContainer) {
        TABS.forEach { t ->
            val on = nav.at.route.page == t.key; val n = state?.counts?.let(t.count) ?: 0
            ShortNavigationBarItem(
                on, { nav.go("/${t.key}") }, label = { Text(t.label) },
                icon = { BadgedBox({ if (n > 0) Badge(Modifier.offset(7.dp, (-1).dp), containerColor = MaterialTheme.colorScheme.tertiary, contentColor = MaterialTheme.colorScheme.onTertiary) { Text(if (n > 99) "99+" else "$n") } }) { Ic(if (on) t.on else t.icon) } },
            )
        }
    }
}

private class Words(val title: String, val body: String, val error: Boolean, override val actionLabel: String?) : SnackbarVisuals {
    override val message get() = listOf(title, body).filter { it.isNotEmpty() }.joinToString(". ")
    override val duration get() = if (error || actionLabel != null) SnackbarDuration.Long else SnackbarDuration.Short
    override val withDismissAction get() = false
}
@Composable
private fun Said(d: SnackbarData) {
    val w = d.visuals as? Words; val c = MaterialTheme.colorScheme; val bad = w?.error == true
    Snackbar(
        Modifier.padding(12.dp), shape = RoundedCornerShape(16.dp), containerColor = if (bad) c.errorContainer else c.inverseSurface, contentColor = if (bad) c.onErrorContainer else c.inverseOnSurface,
        action = d.visuals.actionLabel?.let { l -> { TextButton({ d.performAction() }, colors = ButtonDefaults.textButtonColors(contentColor = if (bad) c.onErrorContainer else c.inversePrimary)) { Text(l) } } },
    ) {
        Column {
            Text(w?.title ?: d.visuals.message, style = MaterialTheme.typography.labelLarge, maxLines = 3, overflow = TextOverflow.Ellipsis)
            if (!w?.body.isNullOrEmpty()) Text(w!!.body, style = MaterialTheme.typography.bodySmall, maxLines = 3, overflow = TextOverflow.Ellipsis)
        }
    }
}

@Composable
private fun Ask(store: Store) {
    val q = store.question.collectAsStateWithLifecycle().value ?: return
    val c = MaterialTheme.colorScheme; val close = { store.question.value = null }
    AlertDialog(
        close, title = { Text(q.title) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                if (q.body.isNotEmpty()) Text(q.body, style = MaterialTheme.typography.bodyMedium)
                q.list.forEach { Text(it, Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(c.surfaceContainerHighest).padding(12.dp), style = MaterialTheme.typography.bodyMedium, maxLines = 8, overflow = TextOverflow.Ellipsis) }
            }
        },
        confirmButton = { Btn(q.yes, kind = if (q.danger) Kind.Danger else Kind.Go) { close(); q.then() } }, dismissButton = { Btn(q.no, kind = Kind.Quiet, onClick = close) },
    )
}

// ── A page ───────────────────────────────────────────────────────────────────
/** The bar on top, what's wrong with the line to the PC, and the page itself. [content] gets the room to leave free at its end. */
@Composable
fun Page(title: String, subtitle: String = "", big: Boolean = false, actions: @Composable RowScope.() -> Unit = {}, fab: @Composable () -> Unit = {}, content: @Composable (Dp) -> Unit) {
    val nav = LocalNav.current; val tab = nav.at.route.tab && remember { nav.at.route.tab }
    val scroll = if (big) TopAppBarDefaults.exitUntilCollapsedScrollBehavior() else TopAppBarDefaults.pinnedScrollBehavior()
    val back: @Composable () -> Unit = { if (!tab) IconBtn(R.drawable.i_back, "Back") { nav.back() } }
    val colors = TopAppBarDefaults.topAppBarColors(containerColor = MaterialTheme.colorScheme.surface, scrolledContainerColor = MaterialTheme.colorScheme.surfaceContainer)
    Scaffold(
        Modifier.fillMaxSize().nestedScroll(scroll.nestedScrollConnection), containerColor = MaterialTheme.colorScheme.surface, contentWindowInsets = WindowInsets(0),
        topBar = {
            val name: @Composable () -> Unit = { Text(title, maxLines = 1, overflow = TextOverflow.Ellipsis) }; val sub: (@Composable () -> Unit)? = subtitle.takeIf { it.isNotEmpty() }?.let { { Text(it, maxLines = 1, overflow = TextOverflow.Ellipsis) } }
            if (big) MediumFlexibleTopAppBar(name, subtitle = sub, navigationIcon = back, actions = actions, colors = colors, scrollBehavior = scroll)
            else if (sub != null) TopAppBar(name, sub, navigationIcon = back, actions = actions, colors = colors, scrollBehavior = scroll)
            else TopAppBar(name, navigationIcon = back, actions = actions, colors = colors, scrollBehavior = scroll)
        },
        floatingActionButton = { Box(Modifier.padding(bottom = LocalBottom.current)) { fab() } },
    ) { p -> Column(Modifier.fillMaxSize().padding(p).imePadding()) { Line(); Box(Modifier.weight(1f)) { content(LocalBottom.current + 24.dp) } } }
}

/** Jobs, and what has no tab of its own. */
@Composable
fun RowScope.MainActions() {
    val nav = LocalNav.current; val state by store.state.live(); var open by remember { mutableStateOf(false) }
    val jobs = state?.jobs.orEmpty(); val asks = jobs.count { it.asks }; val n = if (asks > 0) asks else jobs.count { it.live }; val c = MaterialTheme.colorScheme
    val update = state?.machine?.app.o("next") != null
    IconButton({ nav.go("/jobs") }, IconButtonDefaults.shapes()) {
        BadgedBox({ if (n > 0) Badge(Modifier.offset(1.dp, 1.dp), containerColor = if (asks > 0) LocalHue.current.hero else c.secondaryContainer, contentColor = if (asks > 0) LocalHue.current.onHero else c.onSecondaryContainer) { Text("$n") } }) { Ic(R.drawable.i_jobs, name = "Jobs") }
    }
    Box {
        IconButton({ open = true }, IconButtonDefaults.shapes()) { BadgedBox({ if (update) Badge(containerColor = c.primary) }) { Ic(R.drawable.i_more, name = "More") } }
        DropdownMenu(open, { open = false }, shape = RoundedCornerShape(16.dp)) {
            @Composable fun item(t: String, i: Int, f: () -> Unit) = DropdownMenuItem({ Text(t) }, { open = false; f() }, leadingIcon = { Ic(i) })
            item("All commands", R.drawable.i_commands) { nav.go("/commands") }
            item(if (update) "Settings, update ready" else "Settings", R.drawable.i_settings) { nav.go("/settings") }
        }
    }
}

/** Says why nothing new comes in: this phone's Tailscale, or the PC. */
@Composable
fun Line() {
    val store = store; val place by store.place.collectAsStateWithLifecycle(); val waiting by store.waitingCount.collectAsStateWithLifecycle(); val state by store.state.data.collectAsStateWithLifecycle()
    val name = store.pc.collectAsStateWithLifecycle().value?.name ?: "The PC"; val context = LocalContext.current; val c = MaterialTheme.colorScheme
    var late by remember { mutableStateOf(false) }
    LaunchedEffect(place) { late = false; if (place == Place.Looking) { delay(2_500); late = true } }
    val p = place
    AnimatedVisibility(p is Place.Off || p is Place.Refused || p == Place.Looking && late) {
        val bad = p is Place.Refused || (p as? Place.Off)?.tailscale == true
        val kept = if (waiting > 0) "${Fmt.plural(waiting, "decision")} waiting here for it." else if (state != null) "You see what it said last. Ideas and Shorts can still be decided." else ""
        Row(
            Modifier.padding(horizontal = 12.dp, vertical = 4.dp).fillMaxWidth().clip(RoundedCornerShape(20.dp)).background(if (bad) c.errorContainer else c.surfaceContainerHigh).padding(start = 16.dp, top = 8.dp, bottom = 8.dp, end = 8.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            CompositionLocalProvider(LocalContentColor provides if (bad) c.onErrorContainer else c.onSurface) {
                Ic(if (p is Place.Refused) R.drawable.i_warn else if (bad) R.drawable.i_phone else R.drawable.i_offline)
                Column(Modifier.weight(1f).padding(vertical = 4.dp)) {
                    Text(when { p is Place.Refused -> "$name doesn't know this phone"; bad -> "Tailscale isn't connected"; p == Place.Looking -> "Looking for $name"; else -> "Can't reach $name" }, style = MaterialTheme.typography.labelLarge)
                    val more = when { p is Place.Refused -> p.why; bad -> "Phantom reaches your PC over it."; p is Place.Off -> "It's off, or Phantom isn't running there. $kept"; else -> kept }
                    if (more.isNotEmpty()) Text(more, style = MaterialTheme.typography.bodySmall)
                }
                when {
                    p is Place.Refused -> TextButton({ store.unpair() }, colors = ButtonDefaults.textButtonColors(contentColor = LocalContentColor.current)) { Text("Pair again") }
                    bad -> TextButton({ openTailscale(context) }, colors = ButtonDefaults.textButtonColors(contentColor = LocalContentColor.current)) { Text("Open") }
                    p is Place.Off -> IconBtn(R.drawable.i_refresh, "Look again") { store.poke() }
                }
            }
        }
    }
}

fun openTailscale(c: android.content.Context) {
    val app = c.packageManager.getLaunchIntentForPackage("com.tailscale.ipn") ?: Intent(Intent.ACTION_VIEW, Uri.parse("market://details?id=com.tailscale.ipn"))
    runCatching { c.startActivity(app.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }.onFailure { c.phantomSay("Tailscale isn't on this phone. Get it from the Play Store.") }
}
fun openUrl(c: android.content.Context, url: String) {
    if (!url.startsWith("https://") && !url.startsWith("http://")) return
    runCatching { c.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }.onFailure { c.phantomSay("No app here can open that link.") }
}
private fun android.content.Context.phantomSay(t: String) = (applicationContext as me.hassandev.phantom.editor.Phantom).store.oops(t)
