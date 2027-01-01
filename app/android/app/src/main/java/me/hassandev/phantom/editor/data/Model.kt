package me.hassandev.phantom.editor.data

import androidx.compose.runtime.Immutable
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull

// What the engine answers. docs/app-plan.md lists the fields; everything may be missing.

// ── Short ways to read JSON whose fields may be missing ──────────────────────
fun JsonElement?.s(k: String): String = ((this as? JsonObject)?.get(k) as? JsonPrimitive)?.contentOrNull.orEmpty()
fun JsonElement?.f(k: String): Double? = ((this as? JsonObject)?.get(k) as? JsonPrimitive)?.doubleOrNull
fun JsonElement?.b(k: String): Boolean = ((this as? JsonObject)?.get(k) as? JsonPrimitive)?.booleanOrNull == true
fun JsonElement?.a(k: String): List<JsonElement> = ((this as? JsonObject)?.get(k) as? JsonArray).orEmpty()
fun JsonElement?.o(k: String): JsonObject? = (this as? JsonObject)?.get(k) as? JsonObject
fun JsonElement?.has(k: String): Boolean = (this as? JsonObject)?.get(k).let { it != null && it !is JsonNull }

/** Something he can do: open a page here, call the engine, or start a job. */
@Immutable @Serializable
data class Act(val label: String = "", val type: String = "", val route: String = "", val method: String = "POST", val path: String = "", val body: JsonElement? = null, val spec: JsonObject? = null)

@Immutable @Serializable
data class Need(val id: String = "", val kind: String = "", val title: String = "", val detail: String = "", val project: String? = null, val action: Act? = null, val secondary: Act? = null)

@Immutable @Serializable
data class Job(
    val id: String = "", val kind: String = "", val title: String = "", val project: String? = null, val status: String = "", val lane: String = "", val command: String = "",
    val created: String? = null, val started: String? = null, val finished: String? = null, val progress: Float? = null, @SerialName("progress_text") val doing: String? = null,
    val result: String? = null, val question: String? = null, val error: String? = null, val machine: String? = null,
) {
    val live get() = status == "running" || status == "queued" || status == "waiting_pc"
    val asks get() = status == "needs_answer"
}

@Immutable @Serializable
data class Counts(val today: Int = 0, val videos: Int = 0, val shorts: Int = 0, val ideas: Int = 0, val jobs: Int = 0)

@Immutable @Serializable
data class Machine(val role: String = "", val name: String = "", val demo: Boolean = false, val peer: JsonObject? = null, val app: JsonObject? = null)

@Immutable @Serializable
data class State(val machine: Machine = Machine(), val today: List<Need> = emptyList(), val jobs: List<Job> = emptyList(), val counts: Counts = Counts(), val channel: JsonObject? = null)

@Immutable @Serializable
data class Step(val key: String = "", val label: String = "", val done: Boolean = false, val current: Boolean = false)

@Immutable @Serializable
data class Render(val state: String = "", val share: Float? = null, val left: Double? = null, val text: String? = null, val test: Boolean = false)

@Immutable @Serializable
data class Video(
    val id: String = "", val name: String = "", val title: String? = null, @SerialName("stage_num") val stage: Int = 0, @SerialName("stage_name") val stageName: String = "",
    val next: String = "", val action: Act? = null, val thumb: String? = null, val duration: Double? = null, val updated: String? = null, val job: String? = null, val render: Render? = null, val steps: List<Step> = emptyList(),
    @SerialName("public_at") val publicAt: String? = null, @SerialName("uploaded_date") val uploaded: String? = null, @SerialName("scheduled_date") val scheduled: String? = null, @SerialName("yt_url") val yt: String? = null,
    val kept: Boolean = false, @SerialName("leaves_at") val leaves: String? = null,
) {
    val shown get() = title?.takeIf { it.isNotBlank() } ?: name
}

@Immutable @Serializable
data class Videos(val projects: List<Video> = emptyList())

@Immutable @Serializable
data class TitleIdea(val rank: JsonPrimitive? = null, val title: String = "", val total: JsonPrimitive? = null)

@Immutable @Serializable
data class Mark(val label: String = "", val time: Double = 0.0)

@Immutable @Serializable
data class Range(val start: Double = 0.0, val end: Double = 0.0)

@Immutable @Serializable
data class Flag(val start: Double = 0.0, val end: Double? = null, val kind: String = "", val text: String = "", @SerialName("original_start") val from: Double? = null, @SerialName("original_end") val to: Double? = null)

@Immutable @Serializable
data class Summary(val review: List<Flag> = emptyList(), val repetition: List<Flag> = emptyList(), @SerialName("review_note") val reviewNote: String? = null, @SerialName("repetition_note") val repetitionNote: String? = null, val runtime: JsonPrimitive? = null)

@Immutable @Serializable
data class Doc(val name: String = "", val size: Double = 0.0, val mtime: String? = null, val kind: String = "")

@Immutable @Serializable
data class Media(val raw: String? = null, val final: String? = null)

@Immutable @Serializable
data class Upload(
    val ready: Boolean = true, val problems: List<String> = emptyList(), val warnings: List<String> = emptyList(), @SerialName("publish_at") val at: String? = null, val thumbnail: String? = null,
    @SerialName("description_preview") val description: String? = null, @SerialName("post_text") val post: String? = null,
)

@Immutable @Serializable
data class Post(val channel: String = "", val label: String = "", val state: String = "", val at: String? = null, val error: String? = null, val text: String? = null, @SerialName("can_send") val canSend: Boolean = false, @SerialName("not_posted") val notPosted: Boolean = false)

/** One video with everything in it. It has all of [Video] too, which [brief] reads from the same answer. */
@Immutable @Serializable
data class Detail(
    val id: String = "", val outline: String? = null, @SerialName("outline_mtime") val outlineAt: JsonElement? = null, val metadata: JsonObject? = null, val titles: List<TitleIdea> = emptyList(), val mistakes: List<Mark> = emptyList(),
    val cuts: List<Range> = emptyList(), @SerialName("cuts_draft") val cutsDraft: Boolean = false, @SerialName("has_cuts") val hasCuts: Boolean = false, @SerialName("has_mistakes") val hasMistakes: Boolean = false,
    val summary: Summary? = null, val files: List<Doc> = emptyList(), val media: Media = Media(), val upload: Upload = Upload(), val announcements: List<Post> = emptyList(), val thumbnails: List<String> = emptyList(),
    @SerialName("raw_duration") val rawDuration: Double? = null, @SerialName("raw_files") val raws: List<JsonElement> = emptyList(), @SerialName("title_reviewed") val titleReviewed: Boolean? = null, val meanwhile: Act? = null,
    @SerialName("broll_made") val brollMade: Boolean = false, @SerialName("broll_skipped") val brollSkipped: Boolean = false,
    @SerialName("outline_missing_sections") val missing: List<String> = emptyList(), @SerialName("outline_has_cta") val hasCta: Boolean? = null,
    val brief: Video = Video(),
)

@Immutable @Serializable
data class Clip(
    val id: String = "", val project: String = "", val rank: Double? = null, val score: Double? = null, val verdict: String? = null, val duration: Double? = null, val decision: String? = null, val status: String? = null,
    val title: String? = null, @SerialName("hook_line") val hook: String? = null, val scores: Map<String, Double?> = emptyMap(), val idea: String? = null, val reason: String? = null, val transcript: String? = null,
    @SerialName("source_times") val times: String? = null, val media: String? = null, val preview: String? = null, @SerialName("source_media") val source: String? = null, val segments: List<Range> = emptyList(), val problem: String? = null,
) {
    val key get() = "$project/$id"
    val candidate get() = status.isNullOrEmpty() || status == "Candidate"
    val toPick get() = decision.isNullOrEmpty() && candidate
    val toApprove get() = status == "Rendered" && decision != "Discarded"
    val name get() = title?.takeIf { it.isNotBlank() } ?: hook.orEmpty()
}

@Immutable @Serializable
data class Clips(val clips: List<Clip> = emptyList(), @SerialName("pending_writes") val saving: Int = 0, val error: String? = null)

@Immutable @Serializable
data class Idea(
    val id: String = "", val idea: String = "", val source: String? = null, @SerialName("source_url") val url: String? = null, @SerialName("source_type") val kind: String? = null, val score: Double? = null,
    val formats: List<String> = emptyList(), val decision: String? = null, val reason: String? = null,
) {
    val open get() = decision.isNullOrEmpty()
    val own get() = kind == "My idea"
    /** The source without its links. */
    val said get() = source.orEmpty().split(Regex("\\s+")).filterNot { it.startsWith("http://") || it.startsWith("https://") }.joinToString(" ")
    val from get() = when (val k = kind.orEmpty().lowercase()) { "youtube" -> "YouTube"; "x" -> "X"; "comments", "comment" -> "Comments"; "outlier" -> "Outliers"; "" -> "Other"; else -> k.replace('_', ' ').replace('-', ' ').replaceFirstChar(Char::uppercase).replace("Yt ", "YouTube ") }
}

@Immutable @Serializable
data class Ideas(val ideas: List<Idea> = emptyList(), @SerialName("pending_writes") val saving: Int = 0, val error: String? = null)

@Immutable @Serializable
data class Day(val date: String = "", val views: Double? = null, val impressions: Double? = null, val ctr: Double? = null, val subscribers: Double? = null) {
    fun of(k: String) = when (k) { "views" -> views; "impressions" -> impressions; "ctr" -> ctr; else -> subscribers }
}

@Immutable @Serializable
data class VideoStat(
    @SerialName("video_id") val id: String = "", val title: String = "", val thumb: String? = null, val published: String? = null, val scheduled: String? = null, val views: Double? = null, val ctr: Double? = null, val impressions: Double? = null,
    @SerialName("avg_view_pct") val watched: Double? = null, val likes: Double? = null, val comments: Double? = null, val project: String? = null, val check: JsonObject? = null,
)

@Immutable @Serializable
data class Comment(val id: String = "", val author: String = "", val text: String = "", @SerialName("video_title") val video: String = "", val published: String = "", val url: String = "")

@Immutable @Serializable
data class Channel(
    @SerialName("fetched_at") val at: String? = null, val error: String? = null, val totals: JsonObject? = null, val previous: JsonObject? = null, val daily: List<Day> = emptyList(), val videos: List<VideoStat> = emptyList(),
    @SerialName("next_upload") val next: JsonObject? = null, val comments: List<Comment> = emptyList(),
)

@Immutable @Serializable
data class Jobs(val jobs: List<Job> = emptyList())

@Immutable @Serializable
data class Recording(val file: String = "", @SerialName("recorded_at") val at: String? = null, val size: Double = 0.0, @SerialName("has_mistakes") val mistakes: Boolean = false, val duration: Double? = null, val writing: Boolean = false, val moving: String? = null)

@Immutable @Serializable
data class Recordings(val recordings: List<Recording> = emptyList(), val candidates: List<String> = emptyList())

@Immutable @Serializable
data class Command(val group: String = "", val name: String = "", val usage: String = "", @SerialName("needs_args") val needs: Boolean = false, val interactive: Boolean = false, val publishes: Boolean = false) {
    val full get() = listOf(group, name).filter { it.isNotEmpty() }.joinToString(" ")
}

@Immutable @Serializable
data class Commands(val commands: List<Command> = emptyList())

@Immutable @Serializable
data class Going(val id: String = "", val title: String = "", val at: String? = null, val undecided: Int = 0)

@Immutable @Serializable
data class Storage(val on: Boolean = false, val going: List<Going> = emptyList(), val kept: List<Going> = emptyList(), val deleted: Int = 0, val freed: Double = 0.0, val free: Double = 0.0)
