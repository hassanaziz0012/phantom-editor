package me.hassandev.phantom.editor.data

import android.content.Context
import androidx.core.content.edit
import kotlinx.coroutines.flow.MutableStateFlow

/** What's set on this phone only. Everything else is a setting of the PC. */
class Settings(context: Context) {
    private val p = context.getSharedPreferences("phone", Context.MODE_PRIVATE)
    private fun flag(key: String, usual: Boolean) = Kept(usual, { p.getBoolean(key, usual) }) { v -> p.edit { putBoolean(key, v) } }

    /** system, light or dark */
    val theme = Kept("system", { p.getString("theme", "system")!! }) { v -> p.edit { putString("theme", v) } }
    val notify = flag("notify", false)
    /** Also while someone is at the PC, who has seen it there. */
    val notifyAlways = flag("notify_always", false)
    /** Play small copies also on Wi-Fi. */
    val small = flag("small", false)
    val ideasList = flag("ideas_list", false)
    val readSize = Kept(1f, { p.getFloat("read_size", 1f) }) { v -> p.edit { putFloat("read_size", v) } }
    val readFocus = flag("read_focus", true)

    /** Seconds since 1970: news up to here was seen or notified. */
    var toldUntil: Double
        get() = Double.fromBits(p.getLong("told", 0))
        set(v) = p.edit { putLong("told", v.toRawBits()) }

    class Kept<T>(usual: T, read: () -> T, private val write: (T) -> Unit) {
        private val s = MutableStateFlow(runCatching(read).getOrDefault(usual))
        val flow: kotlinx.coroutines.flow.StateFlow<T> = s
        var value: T
            get() = s.value
            set(v) { s.value = v; write(v) }
    }
}
