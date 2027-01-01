package me.hassandev.phantom.editor.ui

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject
import me.hassandev.phantom.editor.R
import me.hassandev.phantom.editor.data.Fmt
import me.hassandev.phantom.editor.data.Question
import me.hassandev.phantom.editor.data.Store
import me.hassandev.phantom.editor.data.o
import me.hassandev.phantom.editor.data.s
import me.hassandev.phantom.editor.net.Fail

/** Everything once more before a video goes out, and the button that sends it. */
@Composable
fun Uploading(id: String) {
    val store = store; val nav = LocalNav.current; val scope = rememberCoroutineScope(); val box = remember(id) { store.video(id) }; val d by box.live(); val state by store.state.live(); val c = MaterialTheme.colorScheme
    Page("Review and upload") { end ->
        val v = d ?: return@Page Missing(box); val st = state ?: return@Page Missing(store.state); val p = v.brief; val u = v.upload; val m = v.metadata
        val slot = st.channel.o("next_upload").s("suggested_slot"); val slotOk = Fmt.future(slot); val planned = Fmt.pubDate(u.at?.ifEmpty { null } ?: m.s("publishDate"))
        fun whole(t: String) = Fmt.date(t)?.let(Fmt::iso).orEmpty()
        var dated by rememberSaveable { mutableStateOf(planned.isNotEmpty() || slotOk) }; var at by rememberSaveable { mutableStateOf(whole(planned.ifEmpty { slot })) }
        var x by rememberSaveable { mutableStateOf(true) }; var substack by rememberSaveable { mutableStateOf(true) }; var email by rememberSaveable { mutableStateOf(true) }; var checks by rememberSaveable { mutableStateOf(true) }; var busy by remember { mutableStateOf(false) }; var error by remember { mutableStateOf("") }
        val bad = if (!dated) "" else if (at.isEmpty()) "Pick a date and time." else if (!Fmt.future(at)) "That time has passed. Pick a later one." else ""; val goes = dated && bad.isEmpty(); val title = m.s("title").ifEmpty { p.title.orEmpty() }; val job = p.work(st.jobs)
        val posts = listOf(x, substack, email).count { it }; val n = posts.let { if (it == 0) "" else if (it == 1 && email) ", then 1 email" else ", then ${Fmt.plural(it, "post")}" }
        Scroll(end) {
            if (!p.yt.isNullOrEmpty()) Card(Modifier.padding(bottom = 12.dp), color = c.errorContainer, on = c.onErrorContainer) { Text("This video is on YouTube already", style = MaterialTheme.typography.titleMedium); Text("Uploading it again makes a second one.", style = MaterialTheme.typography.bodyMedium) }
            (u.problems.map { it to true } + u.warnings.map { it to false }).let { l -> l.forEachIndexed { i, (t, stops) ->
                Card(Modifier.padding(bottom = if (i == l.lastIndex) 12.dp else 3.dp), part(i, l.size), if (stops) c.errorContainer else c.surfaceContainerHigh, if (stops) c.onErrorContainer else c.onSurface, PaddingValues(14.dp)) { Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) { Ic(if (stops) R.drawable.i_warn else R.drawable.i_info); Text(t, style = MaterialTheme.typography.bodyLarge) } }
            } }
            YouTubeCard(title, u.thumbnail?.ifEmpty { null } ?: p.thumb, p.duration, if (goes) "Goes public ${Fmt.whenIs(at)}" else "Goes public right after the upload")
            Head("When")
            Ways(listOf("date" to "On a date", "now" to "Right away"), if (dated) "date" else "now", Modifier.padding(bottom = 8.dp)) { dated = it == "date" }
            if (dated) {
                WhenCard(at, bad.ifEmpty { "${Fmt.ago(at)}. It stays private until then." }, bad.isNotEmpty()) { at = it }
                if (slotOk && whole(slot) != at) Btn("Use the best slot, ${Fmt.whenIs(slot)}", kind = Kind.Quiet, icon = R.drawable.i_clock) { at = whole(slot) }
            }
            Head("Tell people"); Dim(if (goes) "These wait until the video is public. Then Today asks you to send them." else "These go out as soon as the video is up.", Modifier.padding(start = 4.dp, bottom = 8.dp))
            Column(verticalArrangement = Arrangement.spacedBy(3.dp)) { Flip("X", "", x, part(0, 3)) { x = it }; Flip("Substack", "", substack, part(1, 3)) { substack = it }; Flip("Email", "To your list", email, part(2, 3)) { email = it } }
            if (x || substack) Quoted("The post", (u.post?.ifEmpty { null } ?: m.s("tweetTemplate")).replace("{title}", title).replace("{url}", "youtu.be/…").ifEmpty { "No post text yet. Add it under Details." })
            if (email) Quoted("The email", "$title\n\n${m.s("description").substringBefore("\n\n")}")
            Quoted("Description", u.description?.ifEmpty { null } ?: m.s("description").ifEmpty { "No description yet." })
            Spacer(Modifier.height(12.dp)); Flip("Run the checks first", "Stops the upload when something in the video looks wrong", checks, RoundedCornerShape(24.dp)) { checks = it }
            val note = if (job != null) "Something is still running for this video." else error.ifEmpty { if (u.problems.isNotEmpty()) "Fix the ${if (u.problems.size == 1) "problem" else "problems"} above first." else "" }
            if (note.isNotEmpty()) Text(note, Modifier.padding(start = 4.dp, top = 16.dp), if (error.isNotEmpty()) c.error else c.onSurfaceVariant, style = MaterialTheme.typography.bodyMedium)
            val label = if (goes) "Upload and schedule" else "Upload and publish now"
            Btn(if (busy) "Starting" else label, Modifier.fillMaxWidth().padding(top = 16.dp), Kind.Go, R.drawable.i_upload, big = true, enabled = u.problems.isEmpty() && u.ready && bad.isEmpty() && job == null && !busy) {
                store.question.value = Question("$label?", if (goes) "It uploads now and goes public ${Fmt.whenIs(at)}$n." else "It's public as soon as it's up$n.", listOf(title), if (goes) "Upload" else "Publish") {
                    error = ""; busy = true
                    store.scope.launch {
                        try {
                            val r = store.link.ask("POST", "${Store.project(id)}/upload", buildJsonObject { put("keep_checks", checks); putJsonObject("announce") { put("x", x); put("substack", substack); put("email", email) }; if (dated) put("publish_at", at) else put("publish_at", JsonNull) })
                            store.state.old(); store.videos.old(); val j = r.o("job").s("id").ifEmpty { r.s("id") }; store.say("Upload started", title, if (j.isEmpty()) "/jobs" else "/jobs/$j"); if (nav.at.route.let { it[1] == id && it[2] == "upload" }) nav.back()
                        } catch (e: Fail) { error = e.message.orEmpty() } finally { busy = false }
                    }
                }
            }
        }
    }
}

@Composable
private fun Quoted(title: String, text: String) {
    var open by remember { mutableStateOf(false) }
    Card(Modifier.padding(top = 8.dp), onClick = { open = !open }) { Dim(title, style = MaterialTheme.typography.labelLarge); Text(text, Modifier.padding(top = 4.dp), style = MaterialTheme.typography.bodyMedium, maxLines = if (open) Int.MAX_VALUE else 5, overflow = TextOverflow.Ellipsis) }
}
