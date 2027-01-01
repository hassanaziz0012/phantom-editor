package me.hassandev.phantom.editor.data

import android.content.Context
import java.io.File
import java.io.IOException
import java.net.URLEncoder
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.Channel as Pipe
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.KSerializer
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.decodeFromJsonElement
import kotlinx.serialization.json.put
import me.hassandev.phantom.editor.BuildConfig
import me.hassandev.phantom.editor.net.Code
import me.hassandev.phantom.editor.net.Fail
import me.hassandev.phantom.editor.net.Link
import me.hassandev.phantom.editor.net.Once
import me.hassandev.phantom.editor.net.Pc
import me.hassandev.phantom.editor.net.Tailnet
import me.hassandev.phantom.editor.net.json
import okhttp3.Request

/** One address of the engine: what it answered last, and whether that's still fresh. */
class Box<T : Any>(val path: String, private val store: Store, private val read: (String) -> T) {
    private val state = MutableStateFlow<T?>(null)
    private val trouble = MutableStateFlow<String?>(null)
    val data: StateFlow<T?> = state
    val error: StateFlow<String?> = trouble
    private var stale = true
    private var busy = false
    private var again = false
    private var edits = 0

    /** What was changed here and isn't on the PC yet, laid over what it says. */
    var overlay: (T) -> T = { it }

    /** A screen shows this: get it if it's missing or old. */
    fun want() { if (stale && !busy) load() }
    fun old() { stale = true; if (state.subscriptionCount.value > 0) load() }

    fun load() {
        if (busy) { again = true; return }
        if (store.place.value !is Place.On && state.value != null) { stale = true; return } // asked again when the PC is back
        busy = true; stale = false
        val had = edits
        store.scope.launch {
            try {
                val text = store.link.text(path)
                val new = withContext(Dispatchers.Default) { read(text) }
                // Something was changed here while the answer was on its way: that answer is old, ask again
                if (had == edits) { state.value = overlay(new); trouble.value = null; store.keep(path, text) } else again = true
            } catch (e: Exception) {
                if (e is kotlinx.coroutines.CancellationException) throw e
                stale = true
                if (e !is IOException) android.util.Log.w("Phantom", "Can't read $path", e)
                trouble.value = if (e is IOException) e.message else "The PC's answer can't be read. Is Phantom there up to date?"
                if ((e as? Fail)?.status == 401) store.poke()
            } finally { busy = false }
            if (again) { again = false; load() }
        }
    }

    /** Change it here at once, before the PC confirms. */
    fun patch(f: (T) -> T) { edits++; state.value = state.value?.let(f) }
    suspend fun restore() {
        if (state.value != null) return
        val old = withContext(Dispatchers.IO) { runCatching { read(store.copy(path).readText()) }.getOrNull() }
        if (old != null && state.value == null) state.value = overlay(old)
    }
    fun forget() { state.value = null; trouble.value = null; stale = true }
}

sealed interface Place {
    data object Looking : Place
    data object On : Place
    /** [tailscale]: it's this phone that isn't connected. */
    data class Off(val tailscale: Boolean) : Place
    /** The PC doesn't know this phone any more. */
    data class Refused(val why: String) : Place
}

class Say(val title: String, val body: String = "", val error: Boolean = false, val route: String = "", val undo: (() -> Unit)? = null)
class Question(val title: String, val body: String = "", val list: List<String> = emptyList(), val yes: String = "OK", val no: String = "Cancel", val danger: Boolean = false, val then: () -> Unit)

/** A decision made while the PC was off. */
@Serializable
private data class Waiting(val method: String, val path: String, val body: JsonObject, val once: String)

/**
 * What the PC says, for every screen. The PC has the only real copy: what's kept here is for looking at while it's off, and may be
 * thrown away any time. As on the laptop, ideas and Shorts can be decided meanwhile. Those wait here and go to the PC when it's back.
 */
class Store(private val context: Context, val net: Tailnet, val scope: CoroutineScope) {
    val link = Link { net.on.value }
    val settings = Settings(context)
    private val cache = File(context.cacheDir, "pc")
    private val pcFile = File(context.filesDir, "pc.json")
    private val queueFile = File(context.filesDir, "waiting.json")

    val pc = MutableStateFlow<Pc?>(null)
    val place = MutableStateFlow<Place>(Place.Looking)
    val says = Pipe<Say>(Pipe.UNLIMITED)
    val question = MutableStateFlow<Question?>(null)

    /** Where a button of the PC wants to go; the shell listens. */
    val goes = Pipe<String>(Pipe.UNLIMITED)

    /** Text shared from another app, for the box where he adds an idea. */
    val sharedIdea = MutableStateFlow<String?>(null)

    private val boxes = mutableListOf<Box<*>>()
    private fun <T : Any> box(path: String, of: KSerializer<T>): Box<T> = Box(path, this) { json.decodeFromString(of, it) }.also { boxes += it }

    val state = box("/api/state", State.serializer())
    val videos = box("/api/projects", Videos.serializer())
    val clips = box("/api/shorts", Clips.serializer())
    val ideas = box("/api/ideas", Ideas.serializer())
    val channel = box("/api/channel", Channel.serializer())
    val jobs = box("/api/jobs", Jobs.serializer())
    val recordings = box("/api/recordings", Recordings.serializer())
    val storage = box("/api/storage", Storage.serializer())
    val commands = box("/api/commands", Commands.serializer())
    val options = box("/api/settings", JsonObject.serializer())
    private val details = LinkedHashMap<String, Box<Detail>>(8, .75f, true)

    fun video(id: String): Box<Detail> = details.getOrPut(id) {
        Box(project(id), this) { t ->
            val o = json.parseToJsonElement(t)
            json.decodeFromJsonElement<Detail>(o).copy(brief = json.decodeFromJsonElement(o))
        }.also { b -> boxes += b; scope.launch { b.restore() } }
    }.also { while (details.size > 6) details.entries.first().let { old -> details.remove(old.key); boxes -= old.value } }

    val drafts = Drafts(this, File(context.filesDir, "drafts.json"))

    init {
        runCatching { json.decodeFromString<Pc>(pcFile.readText()) }.getOrNull()?.let { pc.value = it; link.pc = it }
        ideas.overlay = { d -> waiting().fold(d) { d, w -> w.onto(d) } }
        clips.overlay = { d -> waiting().fold(d) { d, w -> w.onto(d) } }
        scope.launch { for (b in listOf(state, videos, clips, ideas, channel, jobs)) b.restore() }
    }

    // ── The link to the PC ───────────────────────────────────────────────────
    private val bell = MutableStateFlow(0)
    /** He asked, or something says it's different now: look for the PC right away. */
    fun poke() { bell.value++ }

    private suspend fun stirred(rung: Int, moved: Int) { kotlinx.coroutines.flow.merge(bell, net.moved).first { bell.value != rung || net.moved.value != moved } }

    /** Runs while the app is on the screen: finds the PC, then listens to what changes there. */
    suspend fun follow() {
        var wait = 2_000L
        while (true) {
            if (pc.value == null) { pc.first { it != null }; place.value = Place.Looking }
            val (rung, moved) = bell.value to net.moved.value
            if (!BuildConfig.ANY_ADDRESS && !net.on.value) { place.value = Place.Off(tailscale = true); net.moved.first { it != moved || net.on.value }; continue }
            try { link.hello() } catch (e: Fail) {
                place.value = if (e.status == 401) Place.Refused(e.message.orEmpty()) else Place.Off(tailscale = false)
                withTimeoutOrNull(wait) { stirred(rung, moved) }
                wait = if (bell.value != rung || net.moved.value != moved) 2_000 else (wait * 2).coerceAtMost(15_000)
                continue
            }
            wait = 2_000
            place.value = Place.On
            handOver()
            boxes.toList().forEach { it.old() }
            drafts.flushAll()
            runCatching { listen { stirred(rung, moved) } }.onFailure { if (it is kotlinx.coroutines.CancellationException) throw it }
            delay(500)
        }
    }

    private val ears = link.http.newBuilder().readTimeout(45, TimeUnit.SECONDS).build() // the PC says something every 25 seconds
    /** Hears what changes on the PC, until the line breaks, [until] is over or the app leaves the screen. */
    private suspend fun listen(until: suspend () -> Unit) = kotlinx.coroutines.coroutineScope {
        val call = ears.newCall(Request.Builder().url(link.url("/api/events")).build())
        val stop = launch { try { until() } finally { call.cancel() } } // ends the reading below at once
        try {
            withContext(Dispatchers.IO) {
                call.execute().use { r ->
                    if (!r.isSuccessful) throw IOException("${r.code}")
                    val s = r.body.source(); var name = "message"; val data = StringBuilder()
                    while (true) {
                        val l = s.readUtf8Line() ?: return@use
                        when {
                            l.startsWith("event:") -> name = l.drop(6).trim()
                            l.startsWith("data:") -> data.append(l.drop(5).trim())
                            l.isEmpty() && data.isNotEmpty() -> {
                                val n = name; val d = runCatching { json.parseToJsonElement(data.toString()) }.getOrNull()
                                if (d != null) withContext(Dispatchers.Main) { heard(n, d) }
                                name = "message"; data.clear()
                            }
                        }
                    }
                }
            }
        } finally { stop.cancel() }
    }

    private val changed = mutableSetOf<Pair<String, String>>()
    private fun heard(name: String, d: JsonElement) {
        when (name) {
            "change" -> {
                val first = changed.isEmpty()
                d.a("what").forEach { changed += (it as? kotlinx.serialization.json.JsonPrimitive)?.content.orEmpty() to d.s("id") }
                // The state sums everything up, so any change can move it
                if (first) scope.launch { delay(120); val now = changed.toList(); changed.clear(); state.old(); now.forEach { (what, id) -> touched(what, id) } }
            }
            "job" -> {
                val move = { j: Job -> if (j.id == d.s("id")) j.copy(progress = d.f("progress")?.toFloat(), doing = d.s("progress_text"), status = d.s("status").ifEmpty { j.status }) else j }
                jobs.patch { it.copy(jobs = it.jobs.map(move)) }; state.patch { it.copy(jobs = it.jobs.map(move)) }
            }
            "render" -> {
                val render = d.o("render")?.let { runCatching { json.decodeFromJsonElement<Render>(it) }.getOrNull() }
                videos.patch { it.copy(projects = it.projects.map { p -> if (p.id == d.s("id")) p.copy(render = render) else p }) }
                details[d.s("id")]?.patch { it.copy(brief = it.brief.copy(render = render)) }
            }
            "toast" -> { says.trySend(Say(d.s("title"), d.s("body"), d.s("level") == "error", d.s("route"))); settings.toldUntil = System.currentTimeMillis() / 1000.0 + 3 } // the two clocks differ a little
        }
    }
    private fun touched(what: String, id: String) {
        when (what) {
            "projects" -> { videos.old(); recordings.old(); storage.old(); details.filter { id.isEmpty() || it.key == id }.values.toList().forEach { it.old() } }
            "shorts" -> clips.old(); "ideas" -> ideas.old(); "channel" -> channel.old(); "jobs" -> jobs.old(); "settings" -> options.old(); "storage" -> storage.old()
        }
    }

    suspend fun pair(code: Code, name: String) {
        val new = link.pair(code, name)
        withContext(Dispatchers.IO) { pcFile.writeText(json.encodeToString(Pc.serializer(), new)); cache.deleteRecursively() }
        link.pc = new; boxes.forEach { it.forget() }; place.value = Place.Looking; pc.value = new; poke()
    }
    /** Forget the PC. On the PC the phone stays listed until he removes it there. */
    fun unpair() {
        pcFile.delete(); queueFile.delete(); cache.deleteRecursively(); drafts.forget(); queue = emptyList()
        link.pc = null; pc.value = null; boxes.forEach { it.forget() }; details.clear(); place.value = Place.Looking
    }

    // ── Copies for when the PC is off ────────────────────────────────────────
    internal fun copy(path: String) = File(cache, path.filter { it.isLetterOrDigit() }.take(80) + path.hashCode().toUInt() + ".json")
    internal fun keep(path: String, text: String) { scope.launch(Dispatchers.IO) { runCatching { cache.mkdirs(); copy(path).writeText(text) } } }

    // ── Decisions ────────────────────────────────────────────────────────────
    private var queue: List<Waiting>? = null
    private fun waiting(): List<Waiting> = queue ?: (runCatching { json.decodeFromString<List<Waiting>>(queueFile.readText()) }.getOrNull() ?: emptyList()).also { queue = it }
    val waitingCount = MutableStateFlow(0)
    private fun setWaiting(l: List<Waiting>) { queue = l; waitingCount.value = l.size; queueFile.writeText(json.encodeToString(l)) }

    private fun Waiting.onto(d: Ideas): Ideas = when {
        method == "POST" && path == "/api/ideas" -> if (d.ideas.any { it.id == "waiting:$once" || it.idea == body.s("idea") }) d else d.copy(ideas = d.ideas + Idea("waiting:$once", body.s("idea"), body.s("note"), kind = "My idea", decision = body.s("decision")))
        path.startsWith("/api/ideas/") -> d.copy(ideas = d.ideas.map { if (path == "/api/ideas/${enc(it.id)}") it.with(body) else it })
        else -> d
    }
    private fun Waiting.onto(d: Clips): Clips = if (!path.startsWith("/api/shorts/")) d else d.copy(clips = d.clips.map { if (path == "/api/shorts/${enc(it.project)}/${enc(it.id)}") it.with(body) else it })

    /** Saves a decision: on the PC, or here until it's back. Gives back whether that went well. */
    private suspend fun decide(method: String, path: String, body: JsonObject): Boolean {
        val w = Waiting(method, path, body, Once().name)
        if (place.value !is Place.On || waiting().isNotEmpty()) { setWaiting(waiting() + w); if (place.value is Place.On) handOver(); return true }
        return try { link.ask(method, path, body, Once(w.once)); state.old(); true } catch (e: Fail) {
            if (e.away) { setWaiting(waiting() + w); poke(); true } else { says.trySend(Say(e.message.orEmpty(), error = true)); false }
        }
    }
    private var handing = false
    /** The PC is back: it gets what was decided meanwhile, in that order. */
    private suspend fun handOver() {
        if (handing) return
        handing = true
        try {
            while (true) {
                val w = waiting().firstOrNull() ?: break
                try { link.ask(w.method, w.path, w.body, Once(w.once)) } catch (e: Fail) {
                    if (e.away || e.status >= 500) return
                    if (e.status != 409 && e.status != 404) says.trySend(Say("The PC didn't take a decision you made", e.message.orEmpty(), true)) // 409 and 404: it has it, or it's gone there
                }
                setWaiting(waiting().drop(1))
            }
        } finally { handing = false }
    }

    private fun Idea.with(b: JsonObject) = copy(decision = if (b.containsKey("decision")) b.s("decision") else decision, reason = if (b.containsKey("reason")) b.s("reason") else reason)
    private fun Clip.with(b: JsonObject) = copy(decision = if (b.containsKey("decision")) b.s("decision") else decision, status = if (b.containsKey("status")) b.s("status") else status, title = if (b.containsKey("title")) b.s("title") else title)

    fun set(i: Idea, decision: String, reason: String? = null) {
        val body = buildJsonObject { put("decision", decision); if (reason != null) put("reason", reason) }
        val put = { b: JsonObject -> ideas.patch { d -> d.copy(ideas = d.ideas.map { if (it.id == i.id) it.with(b) else it }) } }
        put(body)
        scope.launch {
            val path = "/api/ideas/${enc(i.id)}"
            if (!decide("PATCH", path, body)) put(buildJsonObject { put("decision", i.decision.orEmpty()); put("reason", i.reason.orEmpty()) })
        }
    }
    fun set(c: Clip, body: JsonObject) {
        val put = { b: JsonObject -> clips.patch { d -> d.copy(clips = d.clips.map { if (it.key == c.key) it.with(b) else it }) } }
        put(body)
        scope.launch {
            if (!decide("PATCH", "/api/shorts/${enc(c.project)}/${enc(c.id)}", body)) put(buildJsonObject { put("decision", c.decision.orEmpty()); put("status", c.status.orEmpty()); put("title", c.title.orEmpty()) })
        }
    }
    /** His own idea. While the PC is off it waits here like a decision. Gives back the idea, or why not. */
    suspend fun add(idea: String, note: String, yes: Boolean): Result<Idea> {
        val body = buildJsonObject { put("idea", idea); put("note", note); if (yes) put("decision", "Yes") }
        if (place.value is Place.On) {
            try {
                val new = json.decodeFromJsonElement<Idea>(link.ask("POST", "/api/ideas", body))
                ideas.patch { d -> if (d.ideas.any { it.id == new.id }) d else d.copy(ideas = d.ideas + new) }; ideas.old(); state.old()
                return Result.success(new)
            } catch (e: Fail) { if (!e.away) return Result.failure(e); poke() }
        }
        val w = Waiting("POST", "/api/ideas", body, Once().name)
        if (ideas.data.value?.ideas?.any { it.idea == idea } == true) return Result.failure(Fail(409, "That idea is in the list already."))
        setWaiting(waiting() + w); ideas.patch { w.onto(it) }
        return Result.success(Idea("waiting:${w.once}", idea, note, kind = "My idea"))
    }

    // ── Doing things ─────────────────────────────────────────────────────────
    /** Ask the PC to do something, and say so when it fails. */
    suspend fun tell(method: String, path: String, body: JsonElement? = null): JsonElement? = try { link.ask(method, path, body) } catch (e: Fail) {
        says.trySend(Say(if (e.away && place.value !is Place.On) "Can't reach ${pc.value?.name ?: "the PC"}. Try again when it's back." else e.message.orEmpty(), error = true)); if (e.away) poke(); null
    }
    fun say(title: String, body: String = "", route: String = "", undo: (() -> Unit)? = null) { says.trySend(Say(title, body, false, route, undo)) }
    fun oops(title: String) { says.trySend(Say(title, error = true)) }

    suspend fun start(spec: JsonObject, quiet: Boolean = false): Job? {
        val r = tell("POST", "/api/jobs", spec) ?: return null
        val j = runCatching { json.decodeFromJsonElement<Job>(r.o("job") ?: r) }.getOrNull() ?: return null
        if (!quiet) say("Started", j.title.ifEmpty { spec.s("title") }, if (j.id.isEmpty()) "/jobs" else "/jobs/${j.id}")
        state.old(); jobs.old(); return j
    }

    /** Run a button the PC put on something. What goes public, or out to people, is asked first. */
    fun run(a: Act, title: String = "", detail: String = "") {
        val list = listOf(title, detail).filter { it.isNotBlank() }
        when (a.type) {
            "open" -> goes.trySend(a.route)
            "job" -> {
                val spec = a.spec ?: return
                val public = spec.a("argv").any { val w = (it as? kotlinx.serialization.json.JsonPrimitive)?.content; w == "publish" || w == "post" }
                val go: () -> Unit = { scope.launch { start(spec) } }
                if (public) question.value = Question("${a.label}?", "This goes public on your channel or accounts.", list, a.label, then = go) else go()
            }
            "call" -> {
                val go: () -> Unit = { scope.launch { if (tell(a.method, a.path, a.body ?: JsonObject(emptyMap())) != null) { state.old(); if (a.path.endsWith("/keep") || "/projects/" in a.path) videos.old() } } }
                if (a.path.startsWith("/api/announcements/") && a.body.s("action") == "send") question.value = Question("${a.label}?", "This goes out right away.", list, a.label, then = go) else go()
            }
        }
    }

    fun skipBroll(id: String, name: String, skip: Boolean) {
        scope.launch {
            if (tell("POST", "${project(id)}/skip-broll", buildJsonObject { put("undo", !skip) }) != null) {
                state.old(); videos.old(); details[id]?.old()
                say(if (skip) "B-roll skipped" else "B-roll is back on", name, undo = { skipBroll(id, name, !skip) })
            }
        }
    }
    fun keepVideo(id: String, name: String, on: Boolean) {
        scope.launch {
            if (tell("POST", "${project(id)}/keep", buildJsonObject { put("keep", on) }) != null) {
                state.old(); videos.old(); storage.old(); details[id]?.old()
                say(if (on) "Kept. Its folder stays" else "Not kept. Its seven days start over", name, undo = { keepVideo(id, name, !on) })
            }
        }
    }
    fun refresh(what: String, words: String) { scope.launch { if (tell("POST", "/api/refresh", buildJsonObject { put("what", what) }) != null) say(words) } }

    companion object {
        /** Like encodeURIComponent, which is how the engine writes its own addresses. */
        fun enc(s: String): String = URLEncoder.encode(s, "UTF-8").replace("+", "%20").replace("*", "%2A").replace("%7E", "~")
        fun project(id: String) = "/api/projects/${enc(id)}"
        fun route(id: String, tab: String = "") = "/video/${enc(id)}" + if (tab.isEmpty()) "" else "/$tab"
    }
}

