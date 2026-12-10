package com.khalenk.kai.appk.ui.theme

import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.LocalTextSelectionColors
import androidx.compose.foundation.text.selection.TextSelectionColors
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Surface
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/**
 * v1.0.7: палитра 1-в-1 с тёмной темой khalen-k.com — app.css, `@media (prefers-color-scheme: dark) :root`
 * (снято с сервера только чтением): --bg #0b0d12, --fg #e8eaf0, --muted #8f96a8, --card #141821, --line #252a38,
 * --field #0f1219, --accent #6366f1, --accent-fg #fff, --ok #22c55e, --err #f87171, warn / before / after / info, --link.
 * Приложение, как и раньше (решение v1.0.3), всегда в тёмной теме.
 */
object Kai {
    val Bg = Color(0xFF0B0D12)
    val Fg = Color(0xFFE8EAF0)
    val Muted = Color(0xFF8F96A8)

    /** Подсказка в пустом поле — как у браузера: приглушённый --muted. */
    val Placeholder = Color(0xFF8F96A8).copy(alpha = 0.75f)
    val Card = Color(0xFF141821)
    val Line = Color(0xFF252A38)
    val Field = Color(0xFF0F1219)
    val Accent = Color(0xFF6366F1)

    /** .btn.primary сайта: background var(--accent) — тот же #6366f1, текст --accent-fg (#fff). */
    val AccentButton = Accent
    val AccentFg = Color(0xFFFFFFFF)
    val Ok = Color(0xFF22C55E)
    val Err = Color(0xFFF87171)
    val WarnBg = Color(0xFF3A2E0B)
    val WarnFg = Color(0xFFFDE68A)
    val WarnLine = Color(0xFFB45309)
    val BeforeBg = Color(0xFF2A1416)
    val BeforeLine = Color(0xFF7F1D1D)
    val AfterBg = Color(0xFF0F2417)
    val AfterLine = Color(0xFF166534)
    val InfoBg = Color(0xFF1E1B4B)
    val InfoFg = Color(0xFFC7D2FE)
    val Link = Color(0xFF93C5FD)

    /** --radius: 14px — .card; .btn / поля — 10px; .note, .drop, .preview, .consent-strong — 12px; .pill / .chip — 999px. */
    val CardShape = RoundedCornerShape(14.dp)
    val ButtonShape = RoundedCornerShape(10.dp)
    val NoteShape = RoundedCornerShape(12.dp)
    val ChipShape = RoundedCornerShape(999.dp)

    /** .card { padding:20px } на телефоне (≤ 720px). */
    val CardPadding = 20.dp
}

private val scheme = darkColorScheme(
    primary = Kai.Accent,
    onPrimary = Kai.AccentFg,
    primaryContainer = Kai.InfoBg,
    onPrimaryContainer = Kai.InfoFg,
    secondary = Kai.Link,
    onSecondary = Kai.Bg,
    secondaryContainer = Kai.InfoBg,
    onSecondaryContainer = Kai.InfoFg,
    tertiary = Kai.Ok,
    onTertiary = Kai.Bg,
    background = Kai.Bg,
    onBackground = Kai.Fg,
    surface = Kai.Card,
    onSurface = Kai.Fg,
    surfaceVariant = Kai.Field,
    onSurfaceVariant = Kai.Muted,
    surfaceTint = Kai.Card,
    surfaceBright = Kai.Card,
    surfaceDim = Kai.Bg,
    inverseSurface = Kai.Fg,
    inverseOnSurface = Kai.Bg,
    inversePrimary = Kai.Accent,
    scrim = Color(0xCC000000),
    surfaceContainerLowest = Kai.Bg,
    surfaceContainerLow = Kai.Card,
    surfaceContainer = Kai.Card,
    surfaceContainerHigh = Kai.Card,
    surfaceContainerHighest = Kai.Line,
    outline = Kai.Line,
    outlineVariant = Kai.Line,
    onTertiaryContainer = Kai.Fg,
    tertiaryContainer = Kai.AfterBg,
    error = Kai.Err,
    onError = Kai.Bg,
    errorContainer = Kai.BeforeBg,
    onErrorContainer = Kai.Err,
)

/**
 * Размеры шрифтов сайта (body line-height 1.5): h1 26px на телефоне (clamp(26px,5vw,34px), line-height 1.15,
 * letter-spacing -.02em), h2 18px, h3 15px, поля 16px, .btn 15px / 600, .note 14px, .small и label 13px.
 */
private val type = Typography(
    headlineSmall = TextStyle(fontSize = 26.sp, fontWeight = FontWeight.Bold, lineHeight = 30.sp, letterSpacing = (-0.52).sp),
    titleLarge = TextStyle(fontSize = 18.sp, fontWeight = FontWeight.Bold, lineHeight = 24.sp),
    titleMedium = TextStyle(fontSize = 18.sp, fontWeight = FontWeight.Bold, lineHeight = 24.sp),
    titleSmall = TextStyle(fontSize = 15.sp, fontWeight = FontWeight.Bold, lineHeight = 22.sp),
    bodyLarge = TextStyle(fontSize = 16.sp, lineHeight = 24.sp),
    bodyMedium = TextStyle(fontSize = 14.sp, lineHeight = 21.sp),
    bodySmall = TextStyle(fontSize = 13.sp, lineHeight = 19.5.sp),
    labelLarge = TextStyle(fontSize = 15.sp, fontWeight = FontWeight.SemiBold),
)

/**
 * Тема принудительно тёмная и не зависит от системной (светлая тема Android, Force Dark, «тёмный режим» MIUI/One UI).
 * Всё содержимое лежит в Surface с фоном [Kai.Bg] и цветом содержимого [Kai.Fg]: у любого Text без явного цвета
 * цвет светлый. Без этого Material 3 берёт чёрный LocalContentColor — так в v1.0.0–v1.0.2 сливался текст на
 * экранах «Условия», «Вход» и «Остановка», нарисованных вне Scaffold.
 */
@Composable
fun KaiTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = scheme,
        typography = type,
        shapes = Shapes(small = Kai.ButtonShape, medium = Kai.CardShape, large = Kai.CardShape),
    ) {
        Surface(modifier = Modifier.fillMaxSize(), color = Kai.Bg, contentColor = Kai.Fg) {
            CompositionLocalProvider(
                LocalContentColor provides Kai.Fg,
                LocalTextSelectionColors provides TextSelectionColors(handleColor = Kai.Accent, backgroundColor = Kai.Accent.copy(alpha = 0.4f)),
                content = content,
            )
        }
    }
}
