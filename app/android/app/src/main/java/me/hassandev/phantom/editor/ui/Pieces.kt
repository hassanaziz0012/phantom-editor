package me.hassandev.phantom.editor.ui

import androidx.annotation.DrawableRes
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.ButtonGroupDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.LinearWavyProgressIndicator
import androidx.compose.material3.LoadingIndicator
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialShapes
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TextFieldColors
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.material3.ToggleButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.material3.toShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import me.hassandev.phantom.editor.R
import me.hassandev.phantom.editor.data.Box as Kept
import me.hassandev.phantom.editor.phantom

val store @Composable get() = LocalContext.current.phantom.store

/** What the PC says at this address, kept fresh while it's on the screen. */
@Composable
fun <T : Any> Kept<T>.live(): State<T?> { LaunchedEffect(this) { want() }; return data.collectAsStateWithLifecycle() }

// ── Small things ─────────────────────────────────────────────────────────────
@Composable
fun Ic(@DrawableRes id: Int, modifier: Modifier = Modifier, tint: Color = LocalContentColor.current, name: String? = null) = Icon(painterResource(id), name, modifier, tint)

@Composable
fun IconBtn(@DrawableRes id: Int, name: String, modifier: Modifier = Modifier, enabled: Boolean = true, tint: Color = LocalContentColor.current, onClick: () -> Unit) =
    IconButton(onClick, IconButtonDefaults.shapes(), modifier, enabled) { Ic(id, tint = if (enabled) tint else tint.copy(alpha = .38f), name = name) }

/** go: the one thing to do next, in blue. normal, quiet (words only), danger. */
enum class Kind { Go, Normal, Quiet, Danger, Hero }

@Composable
fun Btn(label: String, modifier: Modifier = Modifier, kind: Kind = Kind.Normal, @DrawableRes icon: Int? = null, enabled: Boolean = true, big: Boolean = false, onClick: () -> Unit) {
    val c = MaterialTheme.colorScheme; val hue = LocalHue.current
    val height = if (big) ButtonDefaults.MediumContainerHeight else ButtonDefaults.MinHeight
    val colors = when (kind) {
        Kind.Go -> ButtonDefaults.buttonColors()
        Kind.Normal -> ButtonDefaults.buttonColors(containerColor = c.secondaryContainer, contentColor = c.onSecondaryContainer)
        Kind.Danger -> ButtonDefaults.buttonColors(containerColor = c.error, contentColor = c.onError)
        Kind.Hero -> ButtonDefaults.buttonColors(containerColor = hue.onHero, contentColor = hue.hero)
        Kind.Quiet -> return TextButton(onClick, ButtonDefaults.shapes(), modifier.heightIn(height), enabled) { icon?.let { Ic(it, Modifier.size(20.dp)); Spacer(Modifier.width(8.dp)) }; Text(label) }
    }
    Button(onClick, ButtonDefaults.shapesFor(height), modifier.heightIn(height), enabled, colors, contentPadding = ButtonDefaults.contentPaddingFor(height, hasStartIcon = icon != null)) {
        icon?.let { Ic(it, Modifier.size(ButtonDefaults.iconSizeFor(height))); Spacer(Modifier.size(ButtonDefaults.iconSpacingFor(height))) }
        Text(label, style = ButtonDefaults.textStyleFor(height).let { if (big) MaterialTheme.typography.titleMedium else it }, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

/** Corners of one item in a group: round outside, a little between. */
fun part(i: Int, n: Int, outer: Dp = 24.dp, inner: Dp = 6.dp): Shape {
    val top = if (i == 0) outer else inner; val bottom = if (i == n - 1) outer else inner
    return RoundedCornerShape(top, top, bottom, bottom)
}

@Composable
fun Head(title: String, modifier: Modifier = Modifier, note: String = "", count: Int? = null, end: @Composable RowScope.() -> Unit = {}) {
    Row(modifier.fillMaxWidth().padding(start = 4.dp, top = 20.dp, bottom = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        Row(Modifier.weight(1f), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(title, Modifier.semantics { heading() }, style = MaterialTheme.typography.titleLargeEmphasized)
            count?.let { Count(it) }
            if (note.isNotEmpty()) Text(note, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        end()
    }
}
@Composable
fun Count(n: Int, color: Color = MaterialTheme.colorScheme.tertiaryContainer, on: Color = MaterialTheme.colorScheme.onTertiaryContainer) =
    Text("$n", Modifier.clip(CircleShape).background(color).widthIn(min = 24.dp).padding(horizontal = 8.dp, vertical = 3.dp), on, style = MaterialTheme.typography.labelMediumEmphasized, textAlign = TextAlign.Center)

/** A card or a row in a group. */
@Composable
fun Card(modifier: Modifier = Modifier, shape: Shape = RoundedCornerShape(24.dp), color: Color = MaterialTheme.colorScheme.surfaceContainer, on: Color = MaterialTheme.colorScheme.onSurface, pad: PaddingValues = PaddingValues(16.dp), onClick: (() -> Unit)? = null, onLong: (() -> Unit)? = null, content: @Composable ColumnScope.() -> Unit) {
    Surface(modifier.fillMaxWidth().clip(shape).then(if (onClick != null || onLong != null) Modifier.combinedClickable(onClick = onClick ?: {}, onLongClick = onLong) else Modifier), shape, color, on) { Column(Modifier.padding(pad), content = content) }
}

/** The last row of a group that has more. */
@Composable
fun More(text: String, shape: Shape, onClick: () -> Unit) = Card(shape = shape, pad = PaddingValues(14.dp), onClick = onClick) {
    Text(text, Modifier.fillMaxWidth(), MaterialTheme.colorScheme.primary, style = MaterialTheme.typography.labelLarge, textAlign = TextAlign.Center)
}

/** A round-cornered sign for things without a picture of their own. Its shape says what it is, before it's read. */
@Composable
fun Sign(@DrawableRes icon: Int, size: Dp = 48.dp, color: Color = MaterialTheme.colorScheme.surfaceContainerHighest, on: Color = MaterialTheme.colorScheme.onSurfaceVariant, shape: Shape = MaterialShapes.Cookie4Sided.toShape()) =
    Box(Modifier.size(size).clip(shape).background(color), contentAlignment = Alignment.Center) { Ic(icon, Modifier.size(size * .46f), on) }

@Composable
fun Dim(text: String, modifier: Modifier = Modifier, style: TextStyle = MaterialTheme.typography.bodyMedium, lines: Int = Int.MAX_VALUE) =
    Text(text, modifier, MaterialTheme.colorScheme.onSurfaceVariant, style = style, maxLines = lines, overflow = TextOverflow.Ellipsis)

/** How far something is. Without a number it only moves. */
@Composable
fun Going(progress: Float?, modifier: Modifier = Modifier, color: Color = MaterialTheme.colorScheme.primary, track: Color = MaterialTheme.colorScheme.secondaryContainer) {
    if (progress != null && progress >= 0) LinearWavyProgressIndicator({ progress }, modifier.fillMaxWidth(), color, track) else LinearWavyProgressIndicator(modifier.fillMaxWidth(), color, track)
}

/** A few ways to look at the same thing. */
@Composable
fun Ways(items: List<Pair<String, String>>, value: String, modifier: Modifier = Modifier, scroll: Boolean = false, pick: (String) -> Unit) {
    Row(modifier.then(if (scroll) Modifier.horizontalScroll(rememberScrollState()) else Modifier.fillMaxWidth()), horizontalArrangement = Arrangement.spacedBy(ButtonGroupDefaults.ConnectedSpaceBetween)) {
        items.forEachIndexed { i, (k, t) ->
            ToggleButton(
                value == k, { pick(k) }, (if (scroll) Modifier else Modifier.weight(1f)).semantics { role = Role.RadioButton },
                shapes = when (i) { 0 -> ButtonGroupDefaults.connectedLeadingButtonShapes(); items.lastIndex -> ButtonGroupDefaults.connectedTrailingButtonShapes(); else -> ButtonGroupDefaults.connectedMiddleButtonShapes() },
                contentPadding = PaddingValues(horizontal = if (scroll) 16.dp else 8.dp),
            ) { Text(t, maxLines = 1, overflow = TextOverflow.Ellipsis) }
        }
    }
}

@Composable
fun Flip(label: String, note: String, on: Boolean, shape: Shape, enabled: Boolean = true, change: (Boolean) -> Unit) {
    Surface(Modifier.fillMaxWidth().clip(shape).clickable(enabled, role = Role.Switch) { change(!on) }, shape, MaterialTheme.colorScheme.surfaceContainer) {
        Row(Modifier.padding(16.dp), horizontalArrangement = Arrangement.spacedBy(16.dp), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) { Text(label, style = MaterialTheme.typography.titleMedium); if (note.isNotEmpty()) Dim(note) }
            Switch(on, null, enabled = enabled, thumbContent = if (on) ({ Ic(R.drawable.i_check, Modifier.size(16.dp)) }) else null)
        }
    }
}

// ── Whole screens ────────────────────────────────────────────────────────────
@Composable
fun Loading(modifier: Modifier = Modifier) = Box(modifier.fillMaxSize(), contentAlignment = Alignment.Center) { LoadingIndicator(Modifier.size(64.dp).semantics { contentDescription = "Loading" }) }

/** Nothing here, or it can't be shown: a sign, a sentence, a button. */
@Composable
fun Nothing(@DrawableRes icon: Int, title: String, text: String = "", modifier: Modifier = Modifier, button: String = "", onClick: () -> Unit = {}) {
    Column(modifier.fillMaxWidth().padding(32.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(12.dp, Alignment.CenterVertically)) {
        Sign(icon, 96.dp, shape = MaterialShapes.Cookie9Sided.toShape())
        Spacer(Modifier.height(4.dp))
        Text(title, style = MaterialTheme.typography.headlineSmall, textAlign = TextAlign.Center)
        if (text.isNotEmpty()) Dim(text, style = MaterialTheme.typography.bodyLarge.copy(textAlign = TextAlign.Center))
        if (button.isNotEmpty()) Btn(button, Modifier.padding(top = 8.dp), onClick = onClick)
    }
}

/** What to show while there's nothing to show yet: it loads, or why it can't. */
@Composable
fun Missing(box: Kept<*>, modifier: Modifier = Modifier) {
    val error by box.error.collectAsStateWithLifecycle()
    if (error == null) Loading(modifier) else Box(modifier.fillMaxSize(), contentAlignment = Alignment.Center) { Nothing(R.drawable.i_offline, "Can't show this now", error.orEmpty(), button = "Try again") { box.load() } }
}

@Composable
fun Sheet(close: () -> Unit, full: Boolean = true, content: @Composable ColumnScope.() -> Unit) = ModalBottomSheet(close, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = full), containerColor = MaterialTheme.colorScheme.surfaceContainerLow) {
    Column(Modifier.fillMaxWidth().padding(start = 24.dp, end = 24.dp, bottom = 24.dp).navigationBarsPadding(), verticalArrangement = Arrangement.spacedBy(12.dp), content = content)
}

/** What he types in: a filled box without a line, as the line's place is taken by its shape. */
@Composable
fun fieldColors(): TextFieldColors = LocalHue.current.field.let { f ->
    TextFieldDefaults.colors(
        focusedContainerColor = f, unfocusedContainerColor = f, errorContainerColor = f, disabledContainerColor = f,
        focusedIndicatorColor = Color.Transparent, unfocusedIndicatorColor = Color.Transparent, errorIndicatorColor = Color.Transparent, disabledIndicatorColor = Color.Transparent,
    )
}
val FieldShape = RoundedCornerShape(16.dp)
