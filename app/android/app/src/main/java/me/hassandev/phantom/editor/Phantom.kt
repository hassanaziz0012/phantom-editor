package me.hassandev.phantom.editor

import android.app.Application
import android.content.Context
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import me.hassandev.phantom.editor.data.Store
import me.hassandev.phantom.editor.net.Tailnet
import me.hassandev.phantom.editor.ui.Pics

class Phantom : Application() {
    val store by lazy { Store(this, Tailnet(this), CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)) }
    val pics by lazy { Pics(this, store) }

    override fun onTrimMemory(level: Int) { super.onTrimMemory(level); pics.trim(level) }
}

val Context.phantom get() = applicationContext as Phantom
