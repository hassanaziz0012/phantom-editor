package me.hassandev.phantom.editor.ui

import android.content.ComponentCallbacks2
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.LruCache
import androidx.compose.animation.core.Animatable
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import java.io.File
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import me.hassandev.phantom.editor.R
import me.hassandev.phantom.editor.data.Place
import me.hassandev.phantom.editor.data.Store
import me.hassandev.phantom.editor.phantom
import okhttp3.Cache
import okhttp3.CacheControl
import okhttp3.Request

/** Pictures from the PC: the ones just seen in memory, the rest on disk, so they also show while the PC is off. */
class Pics(context: Context, private val store: Store) {
    private val seen = object : LruCache<String, ImageBitmap>(16 shl 20) { override fun sizeOf(k: String, v: ImageBitmap) = v.width * v.height * 4 }
    private val http = store.link.http.newBuilder().cache(Cache(File(context.cacheDir, "pics"), 48L shl 20)).build()
    private val few = Semaphore(4)

    fun now(url: String): ImageBitmap? = seen[url]
    suspend fun get(url: String): ImageBitmap? = seen[url] ?: withContext(Dispatchers.IO) {
        few.withPermit {
            seen[url] ?: load(url)?.also { seen.put(url, it) }
        }
    }
    private fun load(url: String): ImageBitmap? {
        val how = if (store.place.value is Place.On) CacheControl.Builder().build() else CacheControl.Builder().onlyIfCached().maxStale(365, TimeUnit.DAYS).build()
        val bytes = runCatching { http.newCall(Request.Builder().url(store.link.url(url)).cacheControl(how).build()).execute().use { if (it.isSuccessful) it.body.bytes() else null } }.getOrNull() ?: return null
        val o = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, o)
        o.inJustDecodeBounds = false; o.inSampleSize = Integer.highestOneBit((o.outWidth / 1100).coerceAtLeast(1)); o.inPreferredConfig = Bitmap.Config.ARGB_8888
        return runCatching { BitmapFactory.decodeByteArray(bytes, 0, bytes.size, o)?.asImageBitmap() }.getOrNull()
    }
    fun trim(level: Int) { if (level >= ComponentCallbacks2.TRIM_MEMORY_UI_HIDDEN) seen.evictAll() }

    companion object {
        /** The address of a smaller picture, [w] pixels wide. */
        fun sized(url: String, w: Int): String {
            val u = if (url.startsWith("/media/")) "/thumb/" + url.drop(7) else url
            return if ("w=" in u) u.replace(Regex("""\bw=\d+"""), "w=$w") else u + (if ('?' in u) "&" else "?") + "w=$w"
        }
    }
}

@Composable
fun Pic(url: String?, modifier: Modifier = Modifier, width: Int = 480, scale: ContentScale = ContentScale.Crop, none: @Composable BoxScope.() -> Unit = {}) {
    val pics = LocalContext.current.phantom.pics
    val address = remember(url, width) { url?.takeIf { it.isNotEmpty() }?.let { Pics.sized(it, width) } }
    var shown by remember(address) { mutableStateOf(address?.let(pics::now)) }
    val fade = remember(address) { Animatable(if (shown != null) 1f else 0f) }
    val quick = MaterialTheme.motionScheme.defaultEffectsSpec<Float>()
    LaunchedEffect(address) {
        if (shown == null && address != null) try { shown = pics.get(address); fade.animateTo(1f, quick) } catch (e: CancellationException) { throw e }
    }
    Box(modifier, contentAlignment = Alignment.Center) {
        val p = shown
        if (p != null) Image(p, null, Modifier.fillMaxSize().graphicsLayer { alpha = fade.value }, contentScale = scale) else none()
    }
}

/** A video's picture, with its length in the corner. */
@Composable
fun Thumb(url: String?, modifier: Modifier = Modifier, length: String = "", corner: Int = 12, width: Int = 480) {
    Box(modifier.clip(RoundedCornerShape(corner.dp)).background(MaterialTheme.colorScheme.surfaceContainerHighest)) {
        Pic(url, Modifier.fillMaxSize(), width) { Ic(R.drawable.i_image, Modifier.size(24.dp), MaterialTheme.colorScheme.outline) }
        if (length.isNotEmpty() && length != "–") Text(
            length, Modifier.align(Alignment.BottomEnd).padding(4.dp).clip(RoundedCornerShape(6.dp)).background(Color(0xC8000000)).padding(horizontal = 5.dp, vertical = 1.dp),
            color = Color.White, style = MaterialTheme.typography.labelSmall,
        )
    }
}
