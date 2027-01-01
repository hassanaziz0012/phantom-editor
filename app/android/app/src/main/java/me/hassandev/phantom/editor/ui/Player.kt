package me.hassandev.phantom.editor.ui

import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.content.pm.ActivityInfo
import android.os.Handler
import android.view.TextureView
import android.view.WindowManager
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.progressBarRangeInfo
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.setProgress
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.DialogWindowProvider
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.compose.LifecycleStartEffect
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.VideoSize
import androidx.media3.datasource.HttpDataSource
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.DefaultLoadControl
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.Renderer
import androidx.media3.exoplayer.RenderersFactory
import androidx.media3.exoplayer.SeekParameters
import androidx.media3.exoplayer.audio.MediaCodecAudioRenderer
import androidx.media3.exoplayer.mediacodec.MediaCodecSelector
import androidx.media3.exoplayer.source.ClippingMediaSource
import androidx.media3.exoplayer.source.MediaSource
import androidx.media3.exoplayer.source.ProgressiveMediaSource
import androidx.media3.exoplayer.video.MediaCodecVideoRenderer
import androidx.media3.extractor.Extractor
import androidx.media3.extractor.ExtractorsFactory
import androidx.media3.extractor.mkv.MatroskaExtractor
import androidx.media3.extractor.mp4.Mp4Extractor
import androidx.media3.extractor.text.SubtitleParser
import kotlin.math.abs
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import me.hassandev.phantom.editor.R
import me.hassandev.phantom.editor.data.Fmt
import me.hassandev.phantom.editor.data.Range
import me.hassandev.phantom.editor.data.Store
import me.hassandev.phantom.editor.phantom

/** What to play: an address on the PC, and the [parts] of it, one after the other. Without parts all of it. */
@Immutable
data class Film(val url: String, val length: Double = 0.0, val parts: List<Range> = emptyList())

/** Something on the line of the player: a flag, a mistake he marked, a repeat. */
@Immutable
data class Spot(val at: Double, val end: Double? = null, val kind: String = "", val text: String = "")

/**
 * Plays videos from the PC. The player itself is only made once he presses play, and it holds one video at a time.
 * On mobile data it plays the small copy the PC keeps, when it has one.
 */
@Stable
class Deck(private val context: Context, private val store: Store) {
    var film by mutableStateOf<Film?>(null); private set
    var playing by mutableStateOf(false); private set
    var loading by mutableStateOf(false); private set
    var at by mutableDoubleStateOf(0.0); private set
    var length by mutableDoubleStateOf(0.0); private set
    var shape by mutableFloatStateOf(0f); private set // width by height, 0 until it's known
    var drawn by mutableStateOf(false); private set // there's a picture of it on the screen
    var trouble by mutableStateOf<String?>(null); private set
    var quiet by mutableStateOf(false); private set

    /** These are jumped over while it plays. */
    var cuts: List<Range> = emptyList()

    private var player: ExoPlayer? = null
    private var view: TextureView? = null
    private var full = false // the small copy isn't there, play the whole one

    fun show(f: Film?) {
        if (f == film) return
        film = f; full = false; at = 0.0; length = f?.let(::lengthOf) ?: 0.0; drawn = false; trouble = null; shape = 0f
        player?.let { it.playWhenReady = false; it.clearMediaItems() }; playing = false; loading = false
    }
    private fun lengthOf(f: Film) = if (f.parts.isEmpty()) f.length else f.parts.sumOf { it.end - it.start }

    fun attach(v: TextureView) { view = v; player?.setVideoTextureView(v) }
    fun detach(v: TextureView) { if (view === v) { view = null; player?.clearVideoTextureView(v) } }

    fun toggle() { if (playing) pause() else play() }
    fun pause() { player?.playWhenReady = false }
    /** Ready to go, with its first picture on the screen. */
    fun ready() { if (film != null) load() }
    fun play(from: Double? = null) {
        if (film == null) return
        if (from != null) at = from.coerceIn(0.0, maxOf(length, from)) else if (length > 0 && at >= length - .15) at = 0.0
        val fresh = player?.mediaItemCount ?: 0; load(); if (fresh > 0) move(at)
        player?.playWhenReady = true
    }
    fun seek(to: Double) { at = to.coerceIn(0.0, if (length > 0) length else to.coerceAtLeast(0.0)); if ((player?.mediaItemCount ?: 0) > 0) move(at) else if (film != null) load() }
    fun hush(on: Boolean) { quiet = on; player?.volume = if (on) 0f else 1f }

    private fun move(to: Double) {
        val p = player ?: return; val parts = film?.parts.orEmpty(); var left = to
        if (parts.size < 2) return p.seekTo((to * 1000).toLong())
        parts.forEachIndexed { i, r -> val d = r.end - r.start; if (left < d || i == parts.lastIndex) return p.seekTo(i, (left * 1000).toLong()); left -= d }
    }
    private fun where(): Double { val p = player ?: return at; return film?.parts.orEmpty().take(p.currentMediaItemIndex).sumOf { it.end - it.start } + p.currentPosition / 1000.0 }

    private fun load() {
        val f = film ?: return; if (still != null) return; val p = player ?: make().also { player = it; view?.let(it::setVideoTextureView) }
        if (p.mediaItemCount > 0 && trouble == null) return
        trouble = null
        val thin = !full && f.url.startsWith("/media/") && (store.net.costs || store.settings.small.value)
        val address = runCatching { store.link.url((if (thin) "/small/" + f.url.drop(7) else f.url).substringBefore('#')).toString() }.getOrNull() ?: return
        val from = ProgressiveMediaSource.Factory(OkHttpDataSource.Factory(store.link.http), ExtractorsFactory { arrayOf<Extractor>(Mp4Extractor(SubtitleParser.Factory.UNSUPPORTED), MatroskaExtractor(SubtitleParser.Factory.UNSUPPORTED)) })
        val item = MediaItem.fromUri(address)
        p.setMediaSources(if (f.parts.isEmpty()) listOf<MediaSource>(from.createMediaSource(item)) else f.parts.map { r -> ClippingMediaSource.Builder(from.createMediaSource(item)).setStartPositionMs((r.start * 1000).toLong()).setEndPositionMs((r.end * 1000).toLong()).build() })
        move(at); p.prepare()
    }

    private fun make(): ExoPlayer {
        // Only what plays a file from the PC: that keeps the app small
        val renderers = RenderersFactory { h: Handler, v, a, _, _ -> arrayOf<Renderer>(MediaCodecVideoRenderer.Builder(context).setMediaCodecSelector(MediaCodecSelector.DEFAULT).setAllowedJoiningTimeMs(5_000).setEventHandler(h).setEventListener(v).setMaxDroppedFramesToNotify(50).build(), MediaCodecAudioRenderer(context, MediaCodecSelector.DEFAULT, h, a)) }
        val load = DefaultLoadControl.Builder().setBufferDurationsMs(10_000, 30_000, 800, 1_500).setTargetBufferBytes(20 shl 20).setPrioritizeTimeOverSizeThresholds(false).build()
        return ExoPlayer.Builder(context, renderers).setLoadControl(load).build().apply {
            setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_MOVIE).build(), true)
            setHandleAudioBecomingNoisy(true); setSeekParameters(SeekParameters.EXACT); volume = if (quiet) 0f else 1f
            addListener(object : Player.Listener {
                override fun onEvents(p: Player, e: Player.Events) {
                    playing = p.playWhenReady && p.playbackState != Player.STATE_ENDED && p.playbackState != Player.STATE_IDLE
                    loading = p.playbackState == Player.STATE_BUFFERING
                    if (p.playbackState == Player.STATE_ENDED) { p.playWhenReady = false; if (length > 0) at = length }
                    if (film?.parts?.isEmpty() == true && p.duration > 0) length = p.duration / 1000.0
                }
                override fun onVideoSizeChanged(s: VideoSize) { if (s.height > 0) shape = s.width * s.pixelWidthHeightRatio / s.height }
                override fun onRenderedFirstFrame() { drawn = true }
                override fun onPlayerError(e: PlaybackException) {
                    val code = (e.cause as? HttpDataSource.InvalidResponseCodeException)?.responseCode
                    if (!full && code == 404) { full = true; val go = playWhenReady; clearMediaItems(); this@Deck.load(); playWhenReady = go; return } // no small copy
                    playWhenReady = false
                    trouble = when { code == 404 -> "The PC doesn't have this video any more."; e.errorCode in 2000..2999 -> "The PC stopped sending the video."; else -> "This phone can't play this video." }
                    store.poke()
                }
            })
        }
    }

    /** Called while it plays, for the time on the screen. */
    fun tick() {
        val p = player ?: return; if (!playing || p.playbackState != Player.STATE_READY) return
        at = where()
        cuts.find { at >= it.start && at < it.end - .05 }?.let { if (it.end < length - .1) { at = it.end; move(at) } else pause() }
    }
    fun release() { player?.release(); player = null; playing = false; loading = false; drawn = false }

    companion object {
        /** For pictures of the screens, where nothing can play: gives what to show in place of the video. */
        var still: ((String) -> ImageBitmap?)? = null
    }
}

/** A player for this screen. It pauses when the app leaves the screen, and is gone with the page. */
@Composable
fun rememberDeck(): Deck {
    val context = LocalContext.current; val deck = remember { Deck(context.applicationContext, context.phantom.store) }
    DisposableEffect(deck) { onDispose { deck.release() } }
    LifecycleStartEffect(deck) { onStopOrDispose { deck.pause() } }
    LaunchedEffect(deck, deck.playing) { while (isActive && deck.playing) { deck.tick(); delay(40) } }
    val view = LocalView.current
    DisposableEffect(deck.playing) { view.keepScreenOn = deck.playing; onDispose { view.keepScreenOn = false } }
    return deck
}

/** The picture itself: all of it, or filling the room ([cover]). */
@Composable
fun Picture(deck: Deck, poster: String?, modifier: Modifier = Modifier, cover: Boolean = false, still: @Composable BoxScope.() -> Unit = { Pic(poster, Modifier.fillMaxSize(), 960, if (cover) ContentScale.Crop else ContentScale.Fit) }) {
    BoxWithConstraints(modifier.background(Color.Black).clipToBounds(), contentAlignment = Alignment.Center) {
        val room = maxWidth / maxHeight; val s = if (deck.shape > 0) deck.shape else room
        val byWidth = if (cover) s < room else s > room
        if (deck.film != null) AndroidView(
            { TextureView(it) }, Modifier.requiredSize(if (byWidth) maxWidth else maxHeight * s, if (byWidth) maxWidth / s else maxHeight),
            onRelease = { deck.detach(it) }, update = { deck.attach(it) },
        )
        val instead = deck.film?.let { f -> Deck.still?.let { remember(f) { it(f.url) } } }
        if (instead != null) Image(instead, null, Modifier.fillMaxSize(), contentScale = if (cover) ContentScale.Crop else ContentScale.Fit) else if (!deck.drawn) still()
    }
}

/** A video with its buttons over it. Tap for them, tap twice at a side to jump ten seconds. */
@Composable
fun Player(deck: Deck, poster: String?, modifier: Modifier = Modifier, spots: List<Spot> = emptyList(), cuts: List<Range> = emptyList(), from: Double? = null, big: Boolean = false, flip: () -> Unit) {
    var shown by remember { mutableStateOf(true) }; var touched by remember { mutableIntStateOf(0) }
    LaunchedEffect(shown, touched, deck.playing) { if (shown && deck.playing) { delay(2_800); shown = false } }
    LaunchedEffect(deck.playing) { if (!deck.playing) shown = true }
    Box(modifier.pointerInput(deck) {
        detectTapGestures(onTap = { shown = !shown }, onDoubleTap = { o -> touched++; if (o.x < size.width * .35f) deck.seek(deck.at - 10) else if (o.x > size.width * .65f) deck.seek(deck.at + 10) else deck.toggle() })
    }) {
        Picture(deck, poster, Modifier.fillMaxSize())
        CompositionLocalProvider(LocalContentColor provides Color.White) {
            AnimatedVisibility(shown, Modifier.matchParentSize(), enter = fadeIn(), exit = fadeOut()) {
                Box(Modifier.fillMaxSize().background(Brush.verticalGradient(0f to Color(0x66000000), .35f to Color(0x22000000), .6f to Color(0x33000000), 1f to Color(0xCC000000)))) {
                    Row(Modifier.align(Alignment.Center).padding(bottom = 12.dp), horizontalArrangement = Arrangement.spacedBy(28.dp), verticalAlignment = Alignment.CenterVertically) {
                        IconBtn(R.drawable.i_back10, "Back 10 seconds") { touched++; deck.seek(deck.at - 10) }
                        PlayButton(deck, 64) { touched++ }
                        IconBtn(R.drawable.i_forward10, "Forward 10 seconds") { touched++; deck.seek(deck.at + 10) }
                    }
                    Column(Modifier.align(Alignment.BottomCenter).padding(start = 14.dp, end = 6.dp, bottom = 2.dp).then(if (big) Modifier.padding(horizontal = 24.dp, vertical = 12.dp) else Modifier)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text("${Fmt.clock(deck.at)} / ${Fmt.clock(deck.length)}", Modifier.weight(1f), style = MaterialTheme.typography.labelMediumEmphasized)
                            IconBtn(if (deck.quiet) R.drawable.i_mute else R.drawable.i_sound, if (deck.quiet) "Sound on" else "Sound off") { touched++; deck.hush(!deck.quiet) }
                            IconBtn(if (big) R.drawable.i_full_exit else R.drawable.i_full, if (big) "Leave full screen" else "Full screen", onClick = flip)
                        }
                        Timeline(deck, spots, cuts, from, Modifier.padding(end = 8.dp)) { touched++ }
                    }
                }
            }
            deck.trouble?.let { t -> Column(Modifier.fillMaxSize().background(Color(0xCC000000)).padding(16.dp), Arrangement.spacedBy(8.dp, Alignment.CenterVertically), Alignment.CenterHorizontally) { Text(t, style = MaterialTheme.typography.bodyLarge); Btn("Try again") { deck.play() } } }
        }
    }
}

@Composable
fun PlayButton(deck: Deck, size: Int, touch: () -> Unit = {}) {
    val c = MaterialTheme.colorScheme
    FilledIconButton({ touch(); deck.toggle() }, IconButtonDefaults.shapes(CircleShape, RoundedCornerShape(size.dp / 4)), Modifier.size(size.dp), colors = IconButtonDefaults.filledIconButtonColors(Color(0xE6FFFFFF), Color(0xFF121317))) {
        if (deck.loading && deck.playing) LoadingIndicator(Modifier.size((size * .7f).dp), color = Color(0xFF004B93)) else Ic(if (deck.playing) R.drawable.i_pause else R.drawable.i_play, Modifier.size((size / 2).dp), name = if (deck.playing) "Pause" else "Play")
    }
}

/** Where it is, what's marked on it, and what's cut out. Drag anywhere on it. */
@Composable
fun Timeline(deck: Deck, spots: List<Spot>, cuts: List<Range>, from: Double?, modifier: Modifier = Modifier, touch: () -> Unit = {}) {
    val h = LocalHue.current; val c = MaterialTheme.colorScheme; var held by remember { mutableStateOf<Double?>(null) }
    Canvas(
        modifier.fillMaxWidth().height(36.dp).semantics {
            contentDescription = "Position"; stateDescription = "${Fmt.clock(deck.at)} of ${Fmt.clock(deck.length)}"; progressBarRangeInfo = androidx.compose.ui.semantics.ProgressBarRangeInfo(deck.at.toFloat(), 0f..deck.length.toFloat().coerceAtLeast(.01f))
            setProgress { deck.seek(it.toDouble()); true }
        }.pointerInput(deck) {
            awaitEachGesture {
                val d = awaitFirstDown(); d.consume(); touch(); var last = 0L
                fun to(x: Float) = (x / size.width).coerceIn(0f, 1f) * deck.length
                held = to(d.position.x); deck.seek(held!!)
                while (true) {
                    val e = awaitPointerEvent().changes.firstOrNull { it.id == d.id } ?: break
                    if (!e.pressed) break
                    e.consume(); held = to(e.position.x)
                    if (e.uptimeMillis - last > 120) { last = e.uptimeMillis; touch(); deck.seek(held!!) }
                }
                held?.let(deck::seek); held = null
            }
        },
    ) {
        val len = deck.length; val t = 6.dp.toPx(); val y = size.height / 2; val r = CornerRadius(t / 2)
        fun x(s: Double) = if (len > 0) (s / len).toFloat().coerceIn(0f, 1f) * size.width else 0f
        drawRoundRect(Color(0x55FFFFFF), Offset(0f, y - t / 2), Size(size.width, t), r)
        val now = held ?: deck.at
        drawRoundRect(Color.White, Offset(0f, y - t / 2), Size(x(now), t), r)
        cuts.forEach { k -> val a = x(k.start); val w = (x(k.end) - a).coerceAtLeast(3.dp.toPx()); drawRoundRect(Color(0xFF121317), Offset(a - 1.dp.toPx(), y - t / 2 - 1), Size(w + 2.dp.toPx(), t + 2)); drawRoundRect(c.error.copy(alpha = .9f), Offset(a, y - 1.5.dp.toPx()), Size(w, 3.dp.toPx()), r) }
        if (from != null && now > from) drawRoundRect(c.error, Offset(x(from), y - t), Size((x(now) - x(from)).coerceAtLeast(2f), 2 * t), r)
        spots.forEach { s ->
            val col = when (s.kind) { "mistake" -> h.mistake; "repetition" -> h.repeat; else -> h.sound }; val a = x(s.at); val w = ((s.end?.let(::x) ?: a) - a).coerceAtLeast(5.dp.toPx())
            drawRoundRect(Color(0xFF121317), Offset(a - 1.5.dp.toPx(), y - 7.5.dp.toPx()), Size(w + 3.dp.toPx(), 15.dp.toPx()), CornerRadius(4.dp.toPx())); drawRoundRect(if (h.dark) col else col.light(), Offset(a, y - 6.dp.toPx()), Size(w, 12.dp.toPx()), CornerRadius(3.dp.toPx()))
        }
        val k = if (held != null) 10.dp.toPx() else 7.dp.toPx(); drawCircle(Color.White, k, Offset(x(now).coerceIn(k, size.width - k), y))
    }
}
/** The light theme's marks are deep, and this line is on a dark picture. */
private fun Color.light() = androidx.compose.ui.graphics.lerp(this, Color.White, .45f)

/** The same video over the whole screen, on its side. */
@Composable
fun FullScreen(deck: Deck, close: () -> Unit, content: @Composable () -> Unit) {
    val activity = LocalContext.current.activity()
    DisposableEffect(Unit) {
        val was = activity?.requestedOrientation ?: ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        if (deck.shape >= 1f || deck.shape == 0f) activity?.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        onDispose { activity?.requestedOrientation = was }
    }
    Dialog(close, DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        val view = LocalView.current
        LaunchedEffect(Unit) {
            val w = (view.parent as? DialogWindowProvider)?.window ?: return@LaunchedEffect
            w.setDimAmount(1f); w.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON); w.attributes = w.attributes.apply { layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS }
            WindowCompat.getInsetsController(w, view).run { systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE; hide(WindowInsetsCompat.Type.systemBars()) }
        }
        Box(Modifier.fillMaxSize().background(Color.Black)) { content() }
    }
}
fun Context.activity(): Activity? { var c: Context? = this; while (c is ContextWrapper) { if (c is Activity) return c; c = c.baseContext }; return null }
