package me.hassandev.phantom.editor.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialExpressiveTheme
import androidx.compose.material3.MotionScheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import me.hassandev.phantom.editor.R

// Phantom's own colours, from app/DESIGN.md: blue means "do this next" and is never decoration.
// The roles Material has are in the two schemes; the ones it doesn't have are in Hue.

@Immutable
data class Hue(
    val hero: Color, val onHero: Color, val stat: Color, val onStat: Color,
    val sound: Color, val repeat: Color, val mistake: Color, // marks on the player's line only
    val field: Color, val dark: Boolean,
)

private val Dark = darkColorScheme(
    primary = Color(0xFF96BDFF), onPrimary = Color(0xFF002C5B), primaryContainer = Color(0xFF004B93), onPrimaryContainer = Color(0xFFCDDDFF), inversePrimary = Color(0xFF005DB5),
    secondary = Color(0xFFBFC7DC), onSecondary = Color(0xFF293041), secondaryContainer = Color(0xFF3E495E), onSecondaryContainer = Color(0xFFDBE2F5),
    tertiary = Color(0xFFA9D0B3), onTertiary = Color(0xFF12371F), tertiaryContainer = Color(0xFF2B4D36), onTertiaryContainer = Color(0xFFC5ECCE),
    background = Color(0xFF121317), onBackground = Color(0xFFE2E2E7), surface = Color(0xFF121317), onSurface = Color(0xFFE2E2E7), surfaceVariant = Color(0xFF33353A), onSurfaceVariant = Color(0xFFC4C6CF),
    surfaceTint = Color(0xFF96BDFF), inverseSurface = Color(0xFFE2E2E7), inverseOnSurface = Color(0xFF2F3036), error = Color(0xFFFFB4AB), onError = Color(0xFF690005), errorContainer = Color(0xFF7D2B22), onErrorContainer = Color(0xFFFFDAD6),
    outline = Color(0xFF8E9099), outlineVariant = Color(0xFF43474E), surfaceBright = Color(0xFF393B40), surfaceDim = Color(0xFF121317),
    surfaceContainerLowest = Color(0xFF0D0E12), surfaceContainerLow = Color(0xFF191B1F), surfaceContainer = Color(0xFF1D2024), surfaceContainerHigh = Color(0xFF282A2F), surfaceContainerHighest = Color(0xFF33353A),
)
private val DarkHue = Hue(Color(0xFF9FC2FF), Color(0xFF001939), Color(0xFFC5ECCE), Color(0xFF0B2A16), Color(0xFFFFAF74), Color(0xFFC9AEFF), Color(0xFFFFA5DC), Color(0xFF282A2F), true)

private val Light = lightColorScheme(
    primary = Color(0xFF005DB5), onPrimary = Color.White, primaryContainer = Color(0xFFBFD5FF), onPrimaryContainer = Color(0xFF003062), inversePrimary = Color(0xFF96BDFF),
    secondary = Color(0xFF555F75), onSecondary = Color.White, secondaryContainer = Color(0xFFD1DDFA), onSecondaryContainer = Color(0xFF303B52),
    tertiary = Color(0xFF3E6845), onTertiary = Color.White, tertiaryContainer = Color(0xFFC5ECCE), onTertiaryContainer = Color(0xFF1F4A2B),
    background = Color(0xFFF9F9FF), onBackground = Color(0xFF1A1B1E), surface = Color(0xFFF9F9FF), onSurface = Color(0xFF1A1B1E), surfaceVariant = Color(0xFFD8DAE2), onSurfaceVariant = Color(0xFF43474E),
    surfaceTint = Color(0xFF005DB5), inverseSurface = Color(0xFF2F3036), inverseOnSurface = Color(0xFFF0F0F7), error = Color(0xFFBA1A1A), onError = Color.White, errorContainer = Color(0xFFFFDAD6), onErrorContainer = Color(0xFF7D2B22),
    outline = Color(0xFF74777F), outlineVariant = Color(0xFFC4C6CF), surfaceBright = Color(0xFFF9F9FF), surfaceDim = Color(0xFFD8DAE2),
    surfaceContainerLowest = Color.White, surfaceContainerLow = Color(0xFFF3F4FB), surfaceContainer = Color(0xFFEFF0F7), surfaceContainerHigh = Color(0xFFE4E5ED), surfaceContainerHighest = Color(0xFFD8DAE2),
)
private val LightHue = Hue(Color(0xFF1E66CC), Color.White, Color(0xFFA5DCB3), Color(0xFF0B2A16), Color(0xFFA65500), Color(0xFF7754C9), Color(0xFFAC438B), Color.White, false)

val LocalHue = staticCompositionLocalOf { DarkHue }

private val Flex = FontFamily(
    Font(R.font.flex_400, FontWeight.W400), Font(R.font.flex_500, FontWeight.W500), Font(R.font.flex_650, FontWeight.W600), Font(R.font.flex_750, FontWeight.W700), Font(R.font.flex_800, FontWeight.W800),
)
private fun TextStyle.of(w: Int, tight: Boolean = false) = copy(fontFamily = Flex, fontWeight = FontWeight(w), fontFeatureSettings = "tnum", letterSpacing = if (tight) (-0.01 * fontSize.value).sp else letterSpacing)

private val Type = Typography().let { t ->
    t.copy(
        displayLarge = t.displayLarge.of(800, true), displayMedium = t.displayMedium.of(800, true), displaySmall = t.displaySmall.of(700, true),
        headlineLarge = t.headlineLarge.of(700, true), headlineMedium = t.headlineMedium.of(700, true), headlineSmall = t.headlineSmall.of(600, true),
        titleLarge = t.titleLarge.of(600), titleMedium = t.titleMedium.of(600).copy(letterSpacing = 0.sp), titleSmall = t.titleSmall.of(600),
        bodyLarge = t.bodyLarge.of(400).copy(letterSpacing = 0.1.sp), bodyMedium = t.bodyMedium.of(400), bodySmall = t.bodySmall.of(400),
        labelLarge = t.labelLarge.of(600), labelMedium = t.labelMedium.of(500), labelSmall = t.labelSmall.of(500),
        displayLargeEmphasized = t.displayLargeEmphasized.of(800, true), displayMediumEmphasized = t.displayMediumEmphasized.of(800, true), displaySmallEmphasized = t.displaySmallEmphasized.of(800, true),
        headlineLargeEmphasized = t.headlineLargeEmphasized.of(800, true), headlineMediumEmphasized = t.headlineMediumEmphasized.of(800, true), headlineSmallEmphasized = t.headlineSmallEmphasized.of(700, true),
        titleLargeEmphasized = t.titleLargeEmphasized.of(700), titleMediumEmphasized = t.titleMediumEmphasized.of(700), titleSmallEmphasized = t.titleSmallEmphasized.of(700),
        bodyLargeEmphasized = t.bodyLargeEmphasized.of(500), bodyMediumEmphasized = t.bodyMediumEmphasized.of(500), bodySmallEmphasized = t.bodySmallEmphasized.of(500),
        labelLargeEmphasized = t.labelLargeEmphasized.of(700), labelMediumEmphasized = t.labelMediumEmphasized.of(600), labelSmallEmphasized = t.labelSmallEmphasized.of(600),
    )
}

@Composable
fun PhantomTheme(theme: String = "system", content: @Composable () -> Unit) {
    val dark = when (theme) { "light" -> false; "dark" -> true; else -> isSystemInDarkTheme() }
    CompositionLocalProvider(LocalHue provides if (dark) DarkHue else LightHue) {
        MaterialExpressiveTheme(
            colorScheme = if (dark) Dark else Light, motionScheme = MotionScheme.expressive(), typography = Type,
            shapes = Shapes(extraSmall = RoundedCornerShape(8.dp), small = RoundedCornerShape(12.dp), medium = RoundedCornerShape(16.dp), large = RoundedCornerShape(20.dp), extraLarge = RoundedCornerShape(28.dp)),
            content = content,
        )
    }
}
