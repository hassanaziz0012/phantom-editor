package me.hassandev.phantom.editor.ui

import android.os.Build
import android.provider.Settings
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.OffsetMapping
import androidx.compose.ui.text.input.TransformedText
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.launch
import me.hassandev.phantom.editor.BuildConfig
import me.hassandev.phantom.editor.R
import me.hassandev.phantom.editor.net.Code
import me.hassandev.phantom.editor.net.Fail

/** The first screen: gets the code the PC shows, which says where the PC is and that this phone may come in. */
@Composable
fun Pairing() {
    val store = store; val context = LocalContext.current; val scope = rememberCoroutineScope(); val c = MaterialTheme.colorScheme; val h = LocalHue.current; val tailscale by store.net.on.collectAsStateWithLifecycle()
    var typed by rememberSaveable { mutableStateOf("") }; var busy by remember { mutableStateOf(false) }; var error by remember { mutableStateOf("") }; val other = BuildConfig.ANY_ADDRESS && ':' in typed
    val reach = tailscale || BuildConfig.ANY_ADDRESS; val code = Code.of(typed)
    fun pair() {
        val k = code ?: return; if (busy) return; busy = true; error = ""
        scope.launch {
            try { store.pair(k, Settings.Global.getString(context.contentResolver, Settings.Global.DEVICE_NAME) ?: Build.MODEL ?: "Phone") } catch (e: Fail) { error = if (e.away) "The PC doesn't answer. Is it on, with Tailscale connected, and is the code still showing?" else e.message.orEmpty() } finally { busy = false }
        }
    }
    Column(Modifier.fillMaxSize().systemBarsPadding().imePadding().verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.spacedBy(20.dp)) {
        Surface(shape = RoundedCornerShape(40.dp), color = h.hero, contentColor = h.onHero, modifier = Modifier.fillMaxWidth()) {
            Column(Modifier.padding(28.dp)) {
                Row(horizontalArrangement = Arrangement.spacedBy((-10).dp)) { Sign(R.drawable.i_phone, 76.dp, h.onHero, h.hero, MaterialShapes.Cookie9Sided.toShape()); Sign(R.drawable.i_pc, 76.dp, c.tertiaryContainer, c.onTertiaryContainer, MaterialShapes.Clover4Leaf.toShape()) }
                Text("Connect to your PC", Modifier.padding(top = 24.dp, bottom = 6.dp), style = MaterialTheme.typography.displaySmallEmphasized)
                Text("Your videos stay there. This phone looks at them and tells the PC what to do.", style = MaterialTheme.typography.bodyLarge)
            }
        }
        @Composable fun step(n: Int, done: Boolean, title: String, text: String, more: @Composable () -> Unit = {}) = Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
            Box(Modifier.size(36.dp).clip(CircleShape).background(if (done) c.tertiaryContainer else c.secondaryContainer), contentAlignment = Alignment.Center) { if (done) Ic(R.drawable.i_check, Modifier.size(20.dp), c.onTertiaryContainer) else Text("$n", color = c.onSecondaryContainer, style = MaterialTheme.typography.titleMediumEmphasized) }
            Column(Modifier.weight(1f).padding(top = 6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) { Text(title, style = MaterialTheme.typography.titleMedium); Dim(text); more() }
        }
        step(1, tailscale, if (tailscale) "Tailscale is connected" else "Connect Tailscale on this phone", if (tailscale) "That's how the phone finds your PC, at home and away." else "With the same account as on your PC. Phantom only talks over it.") { if (!tailscale) Btn("Open Tailscale", icon = R.drawable.i_out) { openTailscale(context) } }
        step(2, false, "Get a code on the PC", "In Phantom on the PC, open Settings, then Phone, and press Pair a phone.")
        step(3, false, "Type it here", "It works once, for five minutes.")
        TextField(
            typed, { typed = if (BuildConfig.ANY_ADDRESS && (':' in it || '.' in it)) it else Code.clean(it); error = "" }, Modifier.fillMaxWidth(), shape = RoundedCornerShape(28.dp), colors = fieldColors(), singleLine = true, isError = error.isNotEmpty(), supportingText = if (error.isEmpty()) null else ({ Text(error) }),
            placeholder = { Text("XXXX-XXXX-XXXX", Modifier.fillMaxWidth(), style = MaterialTheme.typography.headlineSmall.copy(letterSpacing = 1.sp), textAlign = TextAlign.Center) },
            textStyle = (if (other) MaterialTheme.typography.bodyLarge else MaterialTheme.typography.headlineSmallEmphasized.copy(letterSpacing = 1.sp)).copy(textAlign = TextAlign.Center), visualTransformation = if (other) androidx.compose.ui.text.input.VisualTransformation.None else androidx.compose.ui.text.input.VisualTransformation(::dashes),
            keyboardOptions = KeyboardOptions(KeyboardCapitalization.Characters, false, KeyboardType.Ascii, ImeAction.Done), keyboardActions = KeyboardActions { pair() },
        )
        Btn(if (busy) "Connecting" else "Connect", Modifier.fillMaxWidth(), Kind.Go, big = true, enabled = code != null && !busy && reach, onClick = ::pair)
    }
}
/** ABCDEFGH shows as ABCD-EFGH. */
private fun dashes(t: AnnotatedString): TransformedText {
    val s = t.text.chunked(4).joinToString("-")
    return TransformedText(AnnotatedString(s), object : OffsetMapping { override fun originalToTransformed(offset: Int) = (offset + if (offset == 0) 0 else (offset - 1) / 4).coerceAtMost(s.length); override fun transformedToOriginal(offset: Int) = (offset - offset / 5).coerceIn(0, t.length) })
}
