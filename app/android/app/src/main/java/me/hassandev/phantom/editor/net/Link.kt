package me.hassandev.phantom.editor.net

import java.io.IOException
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.concurrent.TimeUnit
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.put
import me.hassandev.phantom.editor.BuildConfig
import okhttp3.Call
import okhttp3.Callback
import okhttp3.ConnectionPool
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Interceptor
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okio.Buffer
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/** His PC, as this phone was paired with it. The key never leaves the phone: it only signs what's sent. */
@Serializable
data class Pc(val address: String, val id: String, val key: String, val name: String)

/** Why the PC didn't do it, in words for him. [status] is 0 when it can't be reached. */
class Fail(val status: Int, message: String) : IOException(message) {
    val away get() = status == 0
}

/** Names one thing he did, so the PC does it once, also when the line breaks and it's sent again. */
class Once(val name: String = random())

internal fun random(): String = ByteArray(16).also { SecureRandom().nextBytes(it) }.hex()
internal fun ByteArray.hex() = joinToString("") { "%02x".format(it) }
internal fun String.unhex() = ByteArray(length / 2) { substring(it * 2, it * 2 + 2).toInt(16).toByte() }
internal fun hmac(key: ByteArray, text: String): String =
    Mac.getInstance("HmacSHA256").run { init(SecretKeySpec(key, "HmacSHA256")); doFinal(text.toByteArray()) }.hex()

val json = Json { ignoreUnknownKeys = true; coerceInputValues = true; isLenient = true; explicitNulls = false }

/**
 * Asks Phantom's engine on the PC, over Tailscale. See app/native/src/engine/phone.rs for the other side.
 * Every request is signed with this phone's key, and nothing is sent to an address that isn't Tailscale's:
 * phone companies use the same range of addresses, so [onTailnet] has to say that Tailscale is connected.
 */
class Link(private val onTailnet: () -> Boolean) {
    @Volatile var pc: Pc? = null

    private val sign = Interceptor { chain ->
        val r = chain.request()
        val pc = pc
        if (pc == null || "${r.url.host}:${r.url.port}" != pc.address || r.header(BARE) != null) {
            return@Interceptor chain.proceed(r.newBuilder().removeHeader(BARE).build())
        }
        val time = (System.currentTimeMillis() / 1000).toString()
        // Reading twice does no harm, and a line that broke is asked again by itself
        val once = if (r.method == "GET") random() else (r.tag(Once::class.java) ?: Once()).name
        val sent = MessageDigest.getInstance("SHA-256").digest(r.body?.let { b -> Buffer().also(b::writeTo).readByteArray() } ?: ByteArray(0)).hex()
        val path = r.url.encodedPath + (r.url.encodedQuery?.let { "?$it" } ?: "")
        chain.proceed(
            r.newBuilder().header("X-Phantom-Phone", pc.id).header("X-Phantom-Time", time).header("X-Phantom-Once", once)
                .header("X-Phantom-Body", sent).header("X-Phantom-Sign", hmac(pc.key.unhex(), "${r.method}\n$path\n$time\n$once\n$sent")).build(),
        )
    }

    val http: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(7, TimeUnit.SECONDS).readTimeout(70, TimeUnit.SECONDS).writeTimeout(60, TimeUnit.SECONDS)
        .connectionPool(ConnectionPool(5, 20, TimeUnit.SECONDS)) // the PC lets go of a quiet line after a minute
        .followRedirects(false)
        .addInterceptor { chain -> check(chain.request().url); chain.proceed(chain.request()) }
        .addNetworkInterceptor(sign)
        .build()

    private fun check(url: HttpUrl) {
        if (BuildConfig.ANY_ADDRESS) return
        if (!isTailscale(url.host)) throw IOException("Not a Tailscale address")
        if (!onTailnet()) throw IOException("Tailscale isn't connected")
    }

    fun url(path: String): HttpUrl = "http://${(pc ?: throw Fail(0, "This phone isn't paired with the PC.")).address}$path".toHttpUrl()

    suspend fun ask(method: String, path: String, body: JsonElement? = null, once: Once = Once()): JsonElement =
        read(send(method, path, body?.toString()?.toRequestBody(JSON), once))

    suspend fun text(path: String): String = send("GET", path, null, Once()).let { r -> if (!r.ok) throw refusal(r.code, r.text); r.text }

    suspend fun put(path: String, bytes: ByteArray, type: String): JsonElement =
        read(send("POST", path, bytes.toRequestBody(type.toMediaType()), Once()))

    private fun read(r: Answer): JsonElement {
        if (!r.ok) throw refusal(r.code, r.text)
        return runCatching { json.parseToJsonElement(r.text) }.getOrElse { throw Fail(r.code, "The PC's answer can't be read.") }
    }

    private fun refusal(code: Int, text: String): Fail {
        val words = runCatching { ((json.parseToJsonElement(text) as JsonObject)["error"] as JsonPrimitive).contentOrNull }.getOrNull()
        return Fail(code, words ?: "The PC answered with an error ($code).")
    }

    private suspend fun send(method: String, path: String, body: RequestBody?, once: Once): Answer {
        val r = Request.Builder().url(url(path)).method(method, body ?: if (method == "GET") null else ByteArray(0).toRequestBody()).tag(Once::class.java, once).build()
        return http.newCall(r).answer(writes = method != "GET")
    }

    /** Pairs this phone with the PC that made [code]. */
    suspend fun pair(code: Code, name: String): Pc {
        val body = buildJsonObject { put("secret", code.secret); put("name", name) }.toString().toRequestBody(JSON)
        val got = read(http.newCall(Request.Builder().url("http://${code.address}/api/phone/pair").header(BARE, "1").post(body).build()).answer(writes = false)) as JsonObject
        fun s(k: String) = (got[k] as? JsonPrimitive)?.contentOrNull.orEmpty()
        if (s("key").length != 64 || s("id").isEmpty()) throw Fail(500, "The PC's answer can't be read.")
        return Pc(code.address, s("id"), s("key"), s("name").ifEmpty { "PC" })
    }

    /** Looks for the PC, and makes sure that what answers is the PC: only that knows this phone's key. */
    suspend fun hello() {
        val pc = pc ?: throw Fail(0, "This phone isn't paired with the PC.")
        val challenge = random()
        val r = http.newBuilder().readTimeout(8, TimeUnit.SECONDS).build().newCall(Request.Builder().url(url("/api/phone/hello?challenge=$challenge")).build()).answer(writes = false)
        val proof = ((read(r) as? JsonObject)?.get("proof") as? JsonPrimitive)?.contentOrNull
        if (proof != hmac(pc.key.unhex(), "hello\n$challenge")) throw Fail(0, "Something else answers at the PC's address.")
    }

    private class Answer(val code: Int, val text: String) { val ok get() = code in 200..299 }

    /** All of it is read on OkHttp's own threads: Android stops an app that reads from the network on the main one. */
    private suspend fun Call.answer(writes: Boolean): Answer = suspendCancellableCoroutine { c ->
        c.invokeOnCancellation { cancel() }
        enqueue(object : Callback {
            override fun onResponse(call: Call, response: Response) {
                val a = try { response.use { Answer(it.code, it.body.string()) } } catch (e: IOException) { return onFailure(call, e) }
                c.resume(a)
            }
            override fun onFailure(call: Call, e: IOException) {
                // Once it's connected, what he did may have arrived
                val sent = writes && e !is java.net.ConnectException && e !is java.net.NoRouteToHostException && e !is java.net.UnknownHostException &&
                    !(e is java.net.SocketTimeoutException && e.message?.contains("connect") == true) && e.message?.contains("Tailscale") != true
                c.resumeWithException(Fail(0, if (sent) LOST else "The PC can't be reached."))
            }
        })
    }

    companion object {
        private const val BARE = "X-Unsigned"
        const val LOST = "The PC went away. Check whether it happened before trying again."
        val JSON = "application/json; charset=utf-8".toMediaType()
        val NULL = JsonNull
    }
}

/** 100.64.0.0/10, which Tailscale gives out. */
fun isTailscale(host: String): Boolean {
    val p = host.split('.').map { it.toIntOrNull() ?: return false }
    return p.size == 4 && p[0] == 100 && p[1] in 64..127 && p.all { it in 0..255 }
}

/** What the PC shows for pairing: where it is, and a secret. */
class Code(val address: String, val secret: String) {
    companion object {
        private const val LETTERS = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
        const val LENGTH = 12
        private const val PORT = 8766

        /** What he typed, without spaces and dashes, and with letters that look like others made right. */
        fun clean(typed: String) = typed.uppercase().map { when (it) { 'O' -> '0'; 'I', 'L' -> '1'; else -> it } }.filter { it in LETTERS }.joinToString("").take(LENGTH)

        fun of(typed: String): Code? {
            // For trying it out: "10.0.2.2:8766 ABCD-EFGH-JKMN"
            val at = typed.trim().substringBefore(' ').takeIf { BuildConfig.ANY_ADDRESS && ':' in it }
            val t = clean(if (at != null) typed.trim().substringAfter(' ') else typed)
            if (t.length != LENGTH) return null
            val n = t.fold(0L) { n, c -> (n shl 5) or LETTERS.indexOf(c).toLong() }
            val ip = (n ushr 38).toInt() or 0x64400000
            return Code(at ?: "${ip ushr 24 and 255}.${ip ushr 16 and 255}.${ip ushr 8 and 255}.${ip and 255}:$PORT", t.drop(4))
        }
    }
}
