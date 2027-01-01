package me.hassandev.phantom.editor

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.launch
import me.hassandev.phantom.editor.ui.App
import me.hassandev.phantom.editor.ui.PhantomTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        val store = phantom.store
        // The link to the PC lives as long as the app is on the screen, and not longer
        lifecycleScope.launch { repeatOnLifecycle(Lifecycle.State.STARTED) { store.follow() } }
        if (savedInstanceState == null) take(intent)
        setContent {
            val theme by store.settings.theme.flow.collectAsStateWithLifecycle()
            val dark = when (theme) { "light" -> false; "dark" -> true; else -> isSystemInDarkTheme() }
            LaunchedEffect(dark) {
                val style = if (dark) SystemBarStyle.dark(0) else SystemBarStyle.light(0, 0)
                enableEdgeToEdge(style, style); window.isNavigationBarContrastEnforced = false
            }
            PhantomTheme(theme) { App(store) }
        }
    }

    override fun onNewIntent(intent: Intent) { super.onNewIntent(intent); take(intent) }

    /** A tap on a notification, or a text shared from another app. */
    private fun take(i: Intent) {
        val shared = i.getStringExtra(Intent.EXTRA_TEXT)?.takeIf { i.action == Intent.ACTION_SEND && it.isNotBlank() }
        if (shared != null) { phantom.store.sharedIdea.value = listOfNotNull(i.getStringExtra(Intent.EXTRA_SUBJECT), shared).distinct().joinToString("\n"); phantom.store.goes.trySend("/ideas") }
        // Any app can start this one, so a route only opens a screen: nothing happens without a tap there
        i.getStringExtra(ROUTE)?.let { phantom.store.goes.trySend(it) }
    }

    companion object { const val ROUTE = "route" }
}
