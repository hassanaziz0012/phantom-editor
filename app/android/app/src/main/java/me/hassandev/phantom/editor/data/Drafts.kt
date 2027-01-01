package me.hassandev.phantom.editor.data

import java.io.File
import kotlinx.coroutines.Job as Work
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import me.hassandev.phantom.editor.net.Fail
import me.hassandev.phantom.editor.net.json

/**
 * What he types into a video saves itself a moment after he stops. Until the PC has it, his words are kept here, also over a restart,
 * and never replaced by what the PC says.
 */
class Drafts(private val store: Store, private val file: File) {
    /** [note]: "Saving", "Saved" or why not. [theirs]: the outline was changed somewhere else meanwhile. */
    data class Draft(val value: JsonElement, val note: String = "", val theirs: String? = null, val bad: Boolean = false)
    @Serializable private data class Kept(val video: String, val field: String, val value: JsonElement, val base: JsonElement? = null)

    private val all = MutableStateFlow<Map<Pair<String, String>, Draft>>(emptyMap())
    val flow: StateFlow<Map<Pair<String, String>, Draft>> = all
    private val dirty = mutableSetOf<Pair<String, String>>()
    private val bases = mutableMapOf<String, JsonElement>() // the outline his words are based on
    private val timers = mutableMapOf<Pair<String, String>, Work>()
    private val busy = mutableSetOf<Pair<String, String>>()

    init {
        runCatching { json.decodeFromString<List<Kept>>(file.readText()) }.getOrNull()?.forEach { k ->
            dirty += k.video to k.field; k.base?.let { bases[k.video] = it }; all.value += (k.video to k.field) to Draft(k.value, "Not saved on the PC yet")
        }
    }

    private fun put(key: Pair<String, String>, f: (Draft) -> Draft) { all.value[key]?.let { all.value += key to f(it) } }
    private fun keep() {
        val l = dirty.mapNotNull { k -> all.value[k]?.let { Kept(k.first, k.second, it.value, bases[k.first]) } }
        runCatching { if (l.isEmpty()) file.delete() else file.writeText(json.encodeToString(l)) }
    }

    fun type(video: String, field: String, value: JsonElement, base: JsonElement? = null) {
        val key = video to field
        if (field == "outline" && key !in dirty) bases[video] = base ?: JsonNull
        dirty += key; all.value += key to Draft(value, theirs = all.value[key]?.theirs); keep()
        timers[key]?.cancel(); timers[key] = store.scope.launch { delay(900); flush(key) }
    }

    /** What he typed here isn't on the PC yet, so nothing else may be shown in its place. */
    fun holds(video: String, field: String) = video to field in dirty

    fun flushAll() { dirty.toList().forEach { k -> store.scope.launch { flush(k) } } }

    private suspend fun flush(key: Pair<String, String>) {
        val (video, field) = key; val d = all.value[key] ?: return
        if (key !in dirty || key in busy || d.theirs != null) return
        val path = Store.project(video)
        val body = when (field) {
            "outline" -> buildJsonObject { put("text", d.value); put("base_mtime", bases[video] ?: JsonNull) }
            "timestamps" -> chapters((d.value as JsonPrimitive).content).getOrElse { e -> put(key) { it.copy(note = e.message.orEmpty(), bad = true) }; return }.let { JsonObject(mapOf(field to it)) }
            else -> JsonObject(mapOf(field to d.value))
        }
        busy += key; put(key) { it.copy(note = "Saving", bad = false) }
        try {
            val r = if (field == "outline") store.link.ask("PUT", "$path/outline", body) else store.link.ask("PATCH", "$path/metadata", body)
            val m = (r as? JsonObject)?.get("mtime") ?: (r as? JsonObject)?.get("outline_mtime")
            if (field == "outline" && m != null) bases[video] = m
            store.video(video).patch { v ->
                if (field == "outline") v.copy(outline = (d.value as JsonPrimitive).content, outlineAt = m ?: v.outlineAt) else v.copy(metadata = JsonObject((v.metadata ?: emptyMap()) + body))
            }
            if (all.value[key]?.value == d.value) { dirty -= key; put(key) { it.copy(note = "Saved") } }
        } catch (e: Fail) {
            if (e.status == 409 && field == "outline") {
                val there = runCatching { store.link.ask("GET", path) }.getOrNull()
                put(key) { it.copy(note = "Not saved: it was changed somewhere else", theirs = there.s("outline"), bad = true) }
                (there as? JsonObject)?.get("outline_mtime")?.let { bases[video] = it }
            } else put(key) { it.copy(note = if (e.away) "Kept here, saved when the PC is back" else e.message.orEmpty(), bad = !e.away) }
        } finally { busy -= key; keep() }
        if (key in dirty && all.value[key]?.value != d.value) flush(key)
    }

    /** Both changed the outline: his words here, or the ones on the PC. */
    fun settle(video: String, mine: Boolean) {
        val key = video to "outline"; val d = all.value[key] ?: return
        if (mine) { put(key) { it.copy(theirs = null) }; store.scope.launch { flush(key) } } else { dirty -= key; all.value -= key; keep(); store.video(video).load() }
    }

    /** Left the screen: what's saved needn't stay here. */
    fun tidy(video: String) { all.value = all.value.filterKeys { it.first != video || it in dirty } }
    fun forget() { timers.values.forEach { it.cancel() }; dirty.clear(); bases.clear(); all.value = emptyMap(); file.delete() }

    companion object {
        /** "1:24 The one change" on each line. */
        fun chapters(text: String): Result<JsonArray> = runCatching {
            JsonArray(text.lines().map { it.trim() }.filter { it.isNotEmpty() }.map { l ->
                val (t, topic) = l.split(Regex("\\s+"), 2).let { it[0] to it.getOrElse(1) { "" }.trim() }
                require(topic.isNotEmpty() && Fmt.seconds(t) != null) { "Not saved: \"$l\" needs a time and a name" }
                buildJsonObject { put("timestamp", t); put("topic", topic) }
            })
        }
    }
}
