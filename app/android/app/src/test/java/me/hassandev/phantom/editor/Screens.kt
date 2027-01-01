package me.hassandev.phantom.editor

import android.graphics.BitmapFactory
import android.os.Looper
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isRoot
import androidx.compose.ui.test.junit4.v2.createEmptyComposeRule
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipeUp
import androidx.test.core.app.ActivityScenario
import androidx.test.core.app.ApplicationProvider
import com.github.takahirom.roborazzi.RoborazziOptions
import com.github.takahirom.roborazzi.RoborazziTaskType
import com.github.takahirom.roborazzi.captureScreenRoboImage
import java.io.File
import java.net.HttpURLConnection
import java.net.Proxy
import java.net.URI
import java.time.Duration
import kotlinx.coroutines.launch
import me.hassandev.phantom.editor.data.Place
import me.hassandev.phantom.editor.data.o
import me.hassandev.phantom.editor.data.s
import me.hassandev.phantom.editor.net.Code
import me.hassandev.phantom.editor.net.json
import me.hassandev.phantom.editor.ui.Deck
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode

/**
 * Pairs the real app with the demo engine, goes through it and saves pictures, with no phone or emulator.
 * Not a test: skipped unless SHOTS names a file with one picture on each line, "name | dark | /route | tap | tap". Use app/android/screens.sh.
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [35], qualifiers = "w411dp-h891dp-420dpi")
class Screens {
    @get:Rule val compose = createEmptyComposeRule()
    private val engine = System.getenv("SHOTS_ENGINE") ?: "http://127.0.0.1:8799"

    @Test fun save() {
        val plan = System.getenv("SHOTS"); assumeTrue("only for screens.sh", !plan.isNullOrEmpty())
        compose.mainClock.autoAdvance = false
        Deck.still = ::frame
        val store = ApplicationProvider.getApplicationContext<Phantom>().store
        val code = json.parseToJsonElement(ask("POST", "/api/phone", """{"do":"pair"}""")).let { it.o("pairing").s("code") }
        store.scope.launch { store.pair(Code.of("127.0.0.1:8766 $code")!!, "Pixel 9") }
        until("paired") { store.pc.value != null }
        val out = File(plan!!).absoluteFile.parentFile
        File(plan).readLines().filter { it.isNotBlank() && !it.startsWith("#") }.forEach { line ->
            val (name, dark, route) = line.split('|').map { it.trim() }; val taps = line.split('|').drop(3).map { it.trim() }
            RuntimeEnvironment.setQualifiers(if (dark == "dark") "+night" else "+notnight")
            val s = ActivityScenario.launch<MainActivity>(android.content.Intent(ApplicationProvider.getApplicationContext(), MainActivity::class.java).putExtra(MainActivity.ROUTE, route))
            try {
                until("connected") { store.place.value == Place.On }; settle(30)
                taps.forEach(::tap)
                captureScreenRoboImage(File(out, "$name.png"), RoborazziOptions(taskType = RoborazziTaskType.Record)); println("saved $name")
            } catch (e: Throwable) { println("FAILED $name: $e"); e.printStackTrace() } finally { s.close(); settle(3) }
        }
    }

    /** Lets coroutines and animations finish: some real time, and as much on Android's and the test's clocks. */
    private fun settle(rounds: Int = 14) = repeat(rounds) { Thread.sleep(15); shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(60)); compose.mainClock.advanceTimeBy(60) }
    private fun until(what: String, ok: () -> Boolean) { repeat(400) { if (ok()) return; settle(1) }; error("never $what") }

    /** Taps the first thing with these words, or the last one when they end in "$". */
    private fun tap(words: String) {
        val label = words.removeSuffix("$")
        if (label == "up") { compose.onAllNodes(SemanticsMatcher.keyIsDefined(SemanticsProperties.VerticalScrollAxisRange))[0].performTouchInput { swipeUp(bottom * .85f, bottom * .2f, 300) }; return settle() }
        val clickable = SemanticsMatcher.keyIsDefined(SemanticsActions.OnClick); val named = hasText(label) or hasContentDescription(label); val exact = compose.onAllNodes(clickable and named)
        val nodes = if (exact.fetchSemanticsNodes().isNotEmpty()) exact else compose.onAllNodes(clickable and (hasText(label, substring = true) or hasContentDescription(label, substring = true)))
        if (nodes.fetchSemanticsNodes().isEmpty()) error("nothing to tap named \"$label\". On screen: ${labels()}")
        nodes[if (words.endsWith("$")) nodes.fetchSemanticsNodes().lastIndex else 0].performSemanticsAction(SemanticsActions.OnClick); settle(20)
    }
    private fun labels() = compose.onAllNodes(SemanticsMatcher.keyIsDefined(SemanticsActions.OnClick) and !isRoot()).fetchSemanticsNodes().mapNotNull { n -> n.config.getOrNull(SemanticsProperties.Text)?.firstOrNull()?.text ?: n.config.getOrNull(SemanticsProperties.ContentDescription)?.firstOrNull() }

    private fun ask(method: String, path: String, body: String): String = (URI(engine + path).toURL().openConnection(Proxy.NO_PROXY) as HttpURLConnection).run {
        requestMethod = method; doOutput = true; setRequestProperty("Content-Type", "application/json"); setRequestProperty("X-Phantom", "1"); outputStream.write(body.toByteArray()); (if (responseCode < 400) inputStream else errorStream).readBytes().decodeToString()
    }
    /** One picture out of the video, as nothing plays here. */
    private fun frame(url: String) = runCatching {
        val f = File.createTempFile("frame", ".jpg"); ProcessBuilder("ffmpeg", "-loglevel", "error", "-y", "-ss", "3", "-i", engine + url.substringBefore('#'), "-frames:v", "1", f.path).apply { environment()["no_proxy"] = "127.0.0.1"; environment().remove("http_proxy") }.inheritIO().start().waitFor()
        BitmapFactory.decodeFile(f.path)?.asImageBitmap().also { f.delete() }
    }.getOrNull()
}
