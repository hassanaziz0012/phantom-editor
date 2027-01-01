package me.hassandev.phantom.editor.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import java.time.Instant
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.ZonedDateTime
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import me.hassandev.phantom.editor.R
import me.hassandev.phantom.editor.data.Detail
import me.hassandev.phantom.editor.data.Drafts
import me.hassandev.phantom.editor.data.Fmt
import me.hassandev.phantom.editor.data.Store
import me.hassandev.phantom.editor.data.Video
import me.hassandev.phantom.editor.data.a
import me.hassandev.phantom.editor.data.b
import me.hassandev.phantom.editor.data.s

@Composable
private fun draft(id: String, field: String): Drafts.Draft? = store.drafts.flow.collectAsStateWithLifecycle().value[id to field]

/** What he types here saves itself. [there] is what the PC has. */
@Composable
private fun Auto(id: String, field: String, label: String, there: String, hint: String, lines: Int = 3, caps: Boolean = true) {
    val store = store; val d = draft(id, field); var t by remember { mutableStateOf((d?.value as? JsonPrimitive)?.contentOrNull ?: there) }
    LaunchedEffect(there) { if (!store.drafts.holds(id, field)) t = there }
    TextField(
        t, { t = it; store.drafts.type(id, field, JsonPrimitive(it)) }, Modifier.fillMaxWidth().padding(bottom = 10.dp), label = { Text(label) }, minLines = lines, shape = FieldShape, colors = fieldColors(), isError = d?.bad == true,
        keyboardOptions = KeyboardOptions(if (caps) KeyboardCapitalization.Sentences else KeyboardCapitalization.None), supportingText = { Row { Text(hint, Modifier.weight(1f)); if (!d?.note.isNullOrEmpty()) Text(d!!.note) } },
    )
}

@Composable
fun Details(id: String, p: Video, d: Detail, end: Dp, top: @Composable () -> Unit) {
    val store = store; val m = d.metadata; val post = (draft(id, "tweetTemplate")?.value as? JsonPrimitive)?.contentOrNull ?: m.s("tweetTemplate")
    Scroll(end) {
        top(); Head("Goes public")
        val dd = draft(id, "publishDate"); val date = (dd?.value as? JsonPrimitive)?.contentOrNull ?: Fmt.pubDate(m.s("publishDate").ifEmpty { p.scheduled.orEmpty() })
        val past = date.isNotEmpty() && !Fmt.future(date) && p.yt.isNullOrEmpty()
        WhenCard(date, if (past) "This date has passed. Pick a new one." else if (date.isEmpty()) "Leave it empty to decide when you upload." else Fmt.ago(date), past, clear = true) { store.drafts.type(id, "publishDate", JsonPrimitive(it)) }
        Head("Details")
        Auto(id, "description", "Description", m.s("description"), "", 6)
        Auto(id, "timestamps", "Chapters", m.a("timestamps").joinToString("\n") { "${it.s("timestamp")} ${it.s("topic")}" }, "A time and a name on each line", 4)
        Auto(id, "tweetTemplate", "Post for X and Substack", m.s("tweetTemplate"), if (post.isNotEmpty() && "{url}" !in post) "Add {url} where the video link should go." else "{title} and {url} get filled in.", 4)
        val links = (draft(id, "resources")?.value as? JsonArray ?: m?.get("resources") as? JsonArray).orEmpty(); var edit by remember { mutableStateOf<Int?>(null) }; val c = MaterialTheme.colorScheme
        fun put(l: List<JsonElement>) = store.drafts.type(id, "resources", JsonArray(l))
        Head("Links", count = links.size.takeIf { it > 0 }, note = draft(id, "resources")?.note.orEmpty()) { Btn("Add", kind = Kind.Quiet, icon = R.drawable.i_add) { edit = links.size } }
        links.forEachIndexed { i, r ->
            Card(Modifier.padding(bottom = 3.dp), part(i, links.size), pad = PaddingValues(start = 16.dp, top = 10.dp, bottom = 10.dp, end = 4.dp), onClick = { edit = i }) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(r.s("key").ifEmpty { "No name" }, style = MaterialTheme.typography.titleMedium)
                        Text(r.s("url").ifEmpty { "Needs a link" }, color = if (r.s("url").isEmpty()) c.error else c.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis)
                        if (r.s("quote").isNotEmpty()) Dim("${r.s("timestamp")} \"${r.s("quote")}\"".trim(), style = MaterialTheme.typography.bodySmall, lines = 2)
                    }
                    IconBtn(R.drawable.i_delete, "Remove this link") { put(links.filterIndexed { n, _ -> n != i }) }
                }
            }
        }
        if (links.isEmpty()) Dim("No links yet. They go under the description.", Modifier.padding(horizontal = 4.dp))
        edit?.let { i ->
            val r = links.getOrNull(i) as? JsonObject; var name by remember { mutableStateOf(r.s("key")) }; var url by remember { mutableStateOf(r.s("url")) }
            Sheet({ edit = null }) {
                Text(if (r == null) "New link" else "Link", style = MaterialTheme.typography.headlineSmallEmphasized)
                TextField(name, { name = it }, Modifier.fillMaxWidth(), label = { Text("Name") }, singleLine = true, shape = FieldShape, colors = fieldColors(), keyboardOptions = KeyboardOptions(KeyboardCapitalization.Sentences))
                TextField(url, { url = it.trim() }, Modifier.fillMaxWidth(), label = { Text("Address") }, singleLine = true, shape = FieldShape, colors = fieldColors(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri), placeholder = { Text("https://") })
                Btn("Done", Modifier.fillMaxWidth(), Kind.Go, big = true, enabled = name.isNotBlank()) {
                    val new = JsonObject((r ?: JsonObject(emptyMap())) + mapOf("key" to JsonPrimitive(name.trim()), "url" to JsonPrimitive(url))); put(if (r == null) links + new else links.mapIndexed { n, x -> if (n == i) new else x }); edit = null
                }
            }
        }
    }
}

/** A day and a time, picked with the phone's own pickers. [set] gets it with its offset, or nothing. */
@Composable
fun WhenCard(at: String, hint: String, bad: Boolean, clear: Boolean = false, set: (String) -> Unit) {
    val c = MaterialTheme.colorScheme; val d = Fmt.date(at); var day by remember { mutableStateOf(false) }; var time by remember { mutableStateOf<Long?>(null) }
    Card(shape = RoundedCornerShape(24.dp), onClick = { day = true }) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            Sign(R.drawable.i_calendar, 48.dp, c.secondaryContainer, c.onSecondaryContainer)
            Column(Modifier.weight(1f)) { Text(if (d == null) "No date" else Fmt.whenIs(at).replaceFirstChar { it.uppercase() }, style = MaterialTheme.typography.titleLargeEmphasized); Text(hint, color = if (bad) c.error else c.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium) }
            if (d != null && clear) IconBtn(R.drawable.i_close, "Clear the date") { set("") }
        }
    }
    if (day) {
        val s = rememberDatePickerState((d ?: Fmt.now().plusDays(1)).toLocalDate().atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli())
        DatePickerDialog({ day = false }, { Btn("Pick the time", kind = Kind.Go, enabled = s.selectedDateMillis != null) { day = false; time = s.selectedDateMillis } }, dismissButton = { Btn("Cancel", kind = Kind.Quiet) { day = false } }) { DatePicker(s) }
    }
    time?.let { ms ->
        val s = rememberTimePickerState(d?.hour ?: 22, d?.minute ?: 30, true)
        TimePickerDialog({ time = null }, { Btn("Done", kind = Kind.Go) { val l = Instant.ofEpochMilli(ms).atZone(ZoneOffset.UTC).toLocalDate(); set(Fmt.iso(ZonedDateTime.of(l, java.time.LocalTime.of(s.hour, s.minute), Fmt.now().zone))); time = null } }, { Text("Time") }, dismissButton = { Btn("Cancel", kind = Kind.Quiet) { time = null } }) { TimePicker(s) }
    }
}

// ── Outline ──────────────────────────────────────────────────────────────────
@Composable
fun Outline(id: String, d: Detail, end: Dp, top: @Composable () -> Unit) {
    val store = store; val nav = LocalNav.current; val c = MaterialTheme.colorScheme; val draft = draft(id, "outline"); val there = d.outline.orEmpty()
    var t by remember { mutableStateOf(TextFieldValue((draft?.value as? JsonPrimitive)?.contentOrNull ?: there)) }
    LaunchedEffect(there) { if (!store.drafts.holds(id, "outline") && t.text != there) t = TextFieldValue(there) }
    fun type(v: TextFieldValue) { val changed = v.text != t.text; t = v; if (changed) store.drafts.type(id, "outline", JsonPrimitive(v.text), d.outlineAt) }
    Scroll(end) {
        top(); Spacer(Modifier.height(12.dp))
        val words = t.text.split(Regex("\\s+")).count { it.isNotEmpty() }; val cta = d.hasCta == false
        draft?.theirs?.let { theirs ->
            Card(Modifier.padding(bottom = 12.dp), color = c.errorContainer, on = c.onErrorContainer) {
                Text("The outline was changed on the PC too", style = MaterialTheme.typography.titleMedium); Text("Yours isn't saved yet. Which one stays?", style = MaterialTheme.typography.bodyMedium)
                Text(theirs, Modifier.padding(vertical = 10.dp).fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(c.surface).padding(12.dp), c.onSurface, style = MaterialTheme.typography.bodySmall, maxLines = 10)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) { Btn("Keep mine") { store.drafts.settle(id, true) }; Btn("Take the PC's") { t = TextFieldValue(theirs); store.drafts.settle(id, false) } }
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(bottom = 8.dp)) {
            Column(Modifier.weight(1f).padding(start = 4.dp)) { Text("${Fmt.plural(words, "word")}, about ${Fmt.plural(Math.round(words / 150f).coerceAtLeast(1), "minute")} spoken", style = MaterialTheme.typography.titleSmall); Dim(draft?.note.orEmpty().ifEmpty { "Saves itself as you type" }, style = MaterialTheme.typography.bodySmall) }
            Btn("Read", icon = R.drawable.i_read) { nav.go(Store.route(id, "read")) }
        }
        val miss = d.missing.map { "the $it section" } + if (cta) listOf("a [LIKE / SUBSCRIBE] line") else emptyList()
        if (miss.isNotEmpty()) Card(Modifier.padding(bottom = 10.dp), color = c.secondaryContainer, on = c.onSecondaryContainer, pad = PaddingValues(start = 16.dp, end = 8.dp, top = 8.dp, bottom = 8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Still needs ${miss.joinToString(" and ")}", Modifier.weight(1f).padding(vertical = 6.dp), style = MaterialTheme.typography.bodyMedium)
                if (cta) TextButton({ val i = t.selection.min; type(TextFieldValue(t.text.substring(0, i) + "[LIKE / SUBSCRIBE]" + t.text.substring(i), TextRange(i + 18))) }) { Text("Put it in") }
            }
        }
        TextField(t, ::type, Modifier.fillMaxWidth(), minLines = 14, shape = RoundedCornerShape(24.dp), colors = fieldColors(), textStyle = MaterialTheme.typography.bodyLarge, keyboardOptions = KeyboardOptions(KeyboardCapitalization.Sentences), isError = draft?.bad == true)
    }
}
