package me.hassandev.phantom.editor.ui

import android.Manifest
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import me.hassandev.phantom.editor.BuildConfig
import me.hassandev.phantom.editor.LookIn
import me.hassandev.phantom.editor.R
import me.hassandev.phantom.editor.data.Fmt
import me.hassandev.phantom.editor.data.Going
import me.hassandev.phantom.editor.data.Place
import me.hassandev.phantom.editor.data.Question
import me.hassandev.phantom.editor.data.Script
import me.hassandev.phantom.editor.data.Store
import me.hassandev.phantom.editor.data.b
import me.hassandev.phantom.editor.data.f
import me.hassandev.phantom.editor.data.o
import me.hassandev.phantom.editor.data.s

private val AUTO = listOf(Triple("refresh", "Keep numbers fresh", "Checks the channel, the sheets and your folders in the background."), Triple("process", "Process new recordings", "Starts on its own when a recording is filed and any mistakes are cut."), Triple("plan_shorts", "Find Shorts", "Asks Claude for candidates after each upload."), Triple("fetch_ideas", "Fetch ideas", "Collects new video ideas regularly."))
private val TELL = listOf(Triple("jobs", "Jobs", "When something finishes, fails or has a question."), Triple("upload_window", "Time to upload", "When the last video has gone quiet."), Triple("underperforming", "Video underperforming", "When a new video gets fewer clicks than usual."), Triple("daily", "Waiting on you", "One summary a day, only if something waits."))
private val MODES = listOf("auto" to "Decide for itself, with safety checks", "acceptEdits" to "Edit files, nothing riskier", "plan" to "Only look and plan")

@Composable
fun SettingsPage() {
    val store = store; val scope = rememberCoroutineScope(); val context = LocalContext.current; val c = MaterialTheme.colorScheme; val state by store.state.live(); val place by store.place.collectAsStateWithLifecycle(); val pc by store.pc.collectAsStateWithLifecycle()
    val set = store.settings; val theme by set.theme.flow.collectAsStateWithLifecycle(); val notify by set.notify.flow.collectAsStateWithLifecycle(); val always by set.notifyAlways.flow.collectAsStateWithLifecycle(); val small by set.small.flow.collectAsStateWithLifecycle()
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok -> if (ok) { set.notify.value = true; LookIn.plan(context, true) } else store.oops("Android doesn't let Phantom notify you. Turn it on in the phone's settings for this app.") }
    Page("Settings") { end -> Scroll(end) {
        val name = pc?.name ?: "PC"
        Card(shape = RoundedCornerShape(28.dp), pad = PaddingValues(18.dp)) {
            Row(horizontalArrangement = Arrangement.spacedBy(16.dp), verticalAlignment = Alignment.CenterVertically) {
                val on = place is Place.On
                Sign(R.drawable.i_pc, 56.dp, if (on) c.tertiaryContainer else c.surfaceContainerHighest, if (on) c.onTertiaryContainer else c.onSurfaceVariant)
                Column(Modifier.weight(1f)) { Text(name, style = MaterialTheme.typography.titleLargeEmphasized); Dim((if (on) "Connected" else if ((place as? Place.Off)?.tailscale == true) "Tailscale isn't connected here" else "Not connected") + if (state?.machine?.demo == true) ". Demo data, nothing here is real." else "") }
                Btn("Unpair", kind = Kind.Quiet) { store.question.value = Question("Unpair from $name?", "This phone forgets it, and everything it keeps of it. Your files on the PC stay as they are. To connect again you need a new code from the PC.", yes = "Unpair", danger = true) { LookIn.plan(context, false); store.settings.notify.value = false; store.unpair() } }
            }
        }
        Head("This phone")
        Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Card(shape = part(0, 4)) { Text("Look", Modifier.padding(bottom = 10.dp), style = MaterialTheme.typography.titleMedium); Ways(listOf("system" to "Like the phone", "light" to "Light", "dark" to "Dark"), theme) { set.theme.value = it } }
            Flip("Notify me here", "Looks every 15 minutes for finished jobs, questions and the time to upload", notify, part(1, 4)) { if (it) ask.launch(Manifest.permission.POST_NOTIFICATIONS) else { set.notify.value = false; LookIn.plan(context, false) } }
            Flip("Also while I'm at the PC", "Otherwise it stays quiet, as you see it there", always && notify, part(2, 4), notify) { set.notifyAlways.value = it }
            Flip("Always play small videos", "On mobile data it does that anyway, when the PC has one", small, part(3, 4)) { set.small.value = it }
        }
        Pc()
        Dim("Phantom Editor ${BuildConfig.VERSION_NAME} for Android", Modifier.padding(top = 24.dp, start = 4.dp), MaterialTheme.typography.bodySmall)
    } }
}

/** The settings of the PC itself, which count there and on the laptop too. */
@Composable
private fun Pc() {
    val store = store; val scope = rememberCoroutineScope(); val data by store.options.live(); val storage by store.storage.live(); val state by store.state.live(); val c = MaterialTheme.colorScheme; val nav = LocalNav.current
    val d = data ?: return Box(Modifier.fillMaxWidth().height(160.dp)) { Missing(store.options) }
    fun save(group: String, key: String, v: JsonElement) {
        fun JsonObject.with(k: String, x: JsonElement) = JsonObject(this + (k to x))
        store.options.patch { if (group.isEmpty()) it.with(key, v) else it.with(group, (it.o(group) ?: JsonObject(emptyMap())).with(key, v)) }
        scope.launch { if (store.tell("PATCH", "/api/settings", if (group.isEmpty()) buildJsonObject { put(key, v) } else buildJsonObject { put(group, buildJsonObject { put(key, v) }) }) == null) store.options.load() }
    }
    @Composable fun flips(group: String, l: List<Triple<String, String, String>>, extra: Int = 0) = l.forEachIndexed { i, (k, t, n) -> Flip(t, n, d.o(group).b(k), part(i, l.size + extra)) { save(group, k, JsonPrimitive(it)) } }
    Head("What the PC does by itself"); Column(verticalArrangement = Arrangement.spacedBy(3.dp)) { flips("autopilot", AUTO) }
    Head("What the PC tells you"); var time by remember { mutableStateOf(false) }; val daily = d.o("notify").b("daily"); val at = d.o("notify").s("daily_at").ifEmpty { "10:30" }
    Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
        flips("notify", TELL, if (daily) 1 else 0)
        if (daily) Card(shape = part(4, 5), onClick = { time = true }) { Row(verticalAlignment = Alignment.CenterVertically) { Text("The daily summary comes at", Modifier.weight(1f), style = MaterialTheme.typography.titleMedium); Text(at, color = c.primary, style = MaterialTheme.typography.titleLargeEmphasized) } }
    }
    if (time) { val s = rememberTimePickerState(at.substringBefore(':').toIntOrNull() ?: 10, at.substringAfter(':').toIntOrNull() ?: 30, true); TimePickerDialog({ time = false }, { Btn("Done", kind = Kind.Go) { time = false; save("notify", "daily_at", JsonPrimitive("%02d:%02d".format(s.hour, s.minute))) } }, { Text("Daily summary") }, dismissButton = { Btn("Cancel", kind = Kind.Quiet) { time = false } }) { TimePicker(s) } }
    Head("Your goal"); val goal = d.f("schedule_goal_per_week")?.toInt() ?: 0
    Card { Row(verticalAlignment = Alignment.CenterVertically) { Column(Modifier.weight(1f)) { Text("Videos a week", style = MaterialTheme.typography.titleMedium); Dim(if (goal == 0) "No goal" else "Today counts towards it") }; FilledTonalIconButton({ save("", "schedule_goal_per_week", JsonPrimitive(goal - 1)) }, IconButtonDefaults.shapes(), enabled = goal > 0) { Ic(R.drawable.i_minus, name = "One fewer") }; Text("$goal", Modifier.widthIn(min = 48.dp), style = MaterialTheme.typography.headlineSmallEmphasized, textAlign = androidx.compose.ui.text.style.TextAlign.Center); FilledTonalIconButton({ save("", "schedule_goal_per_week", JsonPrimitive(goal + 1)) }, IconButtonDefaults.shapes(), enabled = goal < 14) { Ic(R.drawable.i_add, name = "One more") } } }
    storage?.let { s -> Storage(s.on, s.going, s.kept, s.deleted, s.freed, s.free) { on -> store.storage.patch { it.copy(on = on) }; scope.launch { store.tell("PATCH", "/api/storage", buildJsonObject { put("on", on) }); store.storage.load(); store.state.old() } } }

    Head("Claude on the PC"); val mode = d.o("claude").s("permission_mode").ifEmpty { "auto" }; val model = d.o("claude").s("model"); var typing by remember { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
        Card(shape = part(0, 4), onClick = { typing = true }) { Text("Model", style = MaterialTheme.typography.titleMedium); Dim(model.ifEmpty { "The usual one" }) }
        (MODES + if (MODES.none { it.first == mode }) listOf(mode to "$mode, set on the PC") else emptyList()).let { l -> l.forEachIndexed { i, (k, t) -> Card(shape = part(i + 1, l.size + 1), color = if (k == mode) c.secondaryContainer else c.surfaceContainer, on = if (k == mode) c.onSecondaryContainer else c.onSurface, onClick = { if (k != mode) save("claude", "permission_mode", JsonPrimitive(k)) }) { Row(verticalAlignment = Alignment.CenterVertically) { Text(t, Modifier.weight(1f), style = MaterialTheme.typography.titleMedium); if (k == mode) Ic(R.drawable.i_check) } } } }
    }
    if (typing) Sheet({ typing = false }) { var t by remember { mutableStateOf(model) }; Text("Model for Claude", style = MaterialTheme.typography.headlineSmallEmphasized); Dim("Leave it empty for the usual one."); TextField(t, { t = it.trim() }, Modifier.fillMaxWidth(), singleLine = true, shape = FieldShape, colors = fieldColors()); Btn("Save", Modifier.fillMaxWidth(), Kind.Go, big = true) { typing = false; save("claude", "model", JsonPrimitive(t)) } }
    Version(state?.machine?.app)
}

@Composable
private fun Storage(on: Boolean, going: List<Going>, kept: List<Going>, deleted: Int, freed: Double, free: Double, set: (Boolean) -> Unit) {
    val store = store; val nav = LocalNav.current; var all by remember { mutableStateOf(false) }
    Head("Space on the PC")
    val sum = listOfNotNull(if (deleted > 0) "${Fmt.plural(deleted, "video")} deleted so far, ${Fmt.size(freed)} freed." else null, if (on) if (going.isEmpty()) "None is waiting to go." else "${Fmt.plural(going.size, "video")} waiting to go." else null, "${Fmt.size(free)} free on the disk.").joinToString(" ")
    val l = going.map { it to false } + kept.map { it to true }; val few = if (all || l.size <= 6) l else l.take(5); val n = 1 + few.size + if (few.size < l.size) 1 else 0
    Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
        Flip("Delete finished videos", "A week after a video is up and its Shorts are decided, its whole folder goes. $sum", on, part(0, n)) { new -> if (new) store.question.value = Question("Delete finished videos by itself?", "Seven days after a video is uploaded and made into Shorts, its whole folder is deleted on the PC, for good. You can keep any of them.", yes = "Turn it on") { set(true) } else set(false) }
        few.forEachIndexed { i, (g, keep) ->
            Card(shape = part(i + 1, n), pad = PaddingValues(start = 16.dp, top = 8.dp, bottom = 8.dp, end = 8.dp), onClick = { nav.go(Store.route(g.id)) }) { Row(verticalAlignment = Alignment.CenterVertically) {
                val day = if (Fmt.future(g.at)) "Deleted on ${Fmt.date(g.at)?.let(Fmt::dayName)}" else "Deleted at the next look, within hours"
                Column(Modifier.weight(1f)) { Text(g.title, style = MaterialTheme.typography.titleMedium, maxLines = 2); Dim(if (keep) "You keep it" else if (g.undecided > 0) "$day, ${Fmt.plural(g.undecided, "clip")} undecided" else day, style = MaterialTheme.typography.bodySmall) }
                Btn(if (keep) "Don't keep" else "Keep", kind = if (keep) Kind.Quiet else Kind.Normal) { store.keepVideo(g.id, g.title, !keep) }
            } }
        }
        if (few.size < l.size) More("Show ${l.size - few.size} more", part(n - 1, n)) { all = true }
    }
}

/** Phantom on the PC: what it is, and the update that's there for it. */
@Composable
private fun Version(u: JsonObject?) {
    val store = store; val scope = rememberCoroutineScope(); val c = MaterialTheme.colorScheme; val own = u.s("version"); val base = own.substringBefore('-'); val next = u.o("next"); val state = next.s("state"); var busy by remember { mutableStateOf(false) }
    Head("Phantom on the PC")
    Card(shape = RoundedCornerShape(28.dp), pad = PaddingValues(18.dp)) {
        Text(if (base.isEmpty() || base == "0.0.0") "Built on the PC" else if ('-' in own) "Version $base and later changes" else "Version $base", style = MaterialTheme.typography.titleMedium)
        Dim(u.s("problem").ifEmpty { if (u.s("checked").isEmpty()) "Not checked yet." else (if (next == null) "It's the newest version. " else "") + "Checked ${Fmt.ago(u.s("checked"))}." })
        if (next != null) {
            Text("Version ${next.s("version")} is ready", Modifier.padding(top = 14.dp), c.primary, style = MaterialTheme.typography.titleLargeEmphasized)
            next.s("notes").lines().map { Script.plain(it.trim().trimStart('#', '-', '*', '+', '•', ' ')) }.filter { it.isNotEmpty() }.forEach { Row(Modifier.padding(top = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) { Dim("•"); Text(it, style = MaterialTheme.typography.bodyMedium) } }
            if (next.s("text").isNotEmpty()) Text(next.s("text"), Modifier.padding(top = 8.dp), if (state == "failed") c.error else c.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium)
        }
        fun act(what: String, done: (JsonElement) -> Unit = {}) { busy = true; scope.launch { store.tell("POST", "/api/update", buildJsonObject { put("do", what) })?.let(done); busy = false; store.state.load() } }
        Row(Modifier.padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            when {
                next == null || state.isEmpty() -> {}
                state == "waiting" -> Btn("Don't install") { act("wait no more") }
                state == "running" -> Btn("Installing", enabled = false) {}
                else -> Btn("Update the PC", kind = Kind.Go, enabled = !busy) { act("install") { r -> store.say(if (r.o("next").s("state") == "waiting") "It's installed when the running work is done" else "Installing version ${next.s("version")}", "The PC goes away for a moment and comes back.") } }
            }
            Btn("Check again", kind = Kind.Quiet, enabled = !busy) { act("check") }
        }
    }
}
