package com.khalenk.kai.appk.ui.components

import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.util.Log
import android.widget.Toast
import androidx.browser.customtabs.CustomTabColorSchemeParams
import androidx.browser.customtabs.CustomTabsIntent
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.khalenk.kai.appk.ui.theme.Kai

/** .card сайта: фон --card, рамка 1px --line, скругление --radius (14px), отступ 20px. */
@Composable
fun KaiCard(
    modifier: Modifier = Modifier,
    background: Color = Kai.Card,
    line: Color = Kai.Line,
    content: @Composable ColumnScope.() -> Unit,
) {
    Column(
        modifier
            .fillMaxWidth()
            .background(background, Kai.CardShape)
            .border(1.dp, line, Kai.CardShape)
            .padding(Kai.CardPadding),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        content = content,
    )
}

/**
 * .note сайта (скругление 12px, отступ 12×14, 14px): INFO — .note.law-mode (фон --info-bg, рамка прозрачная);
 * AI — #law-mode.ai-mode (зелёные --after-bg / --after-line, текст --info-fg); WARN — .note.pii / .note.warn;
 * ERROR — --before-*; OK — --after-*.
 */
enum class NoteStyle { INFO, AI, WARN, ERROR, OK }

@Composable
fun Note(style: NoteStyle, modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    val (bg, line) = when (style) {
        NoteStyle.INFO -> Kai.InfoBg to Kai.InfoBg
        NoteStyle.AI -> Kai.AfterBg to Kai.AfterLine
        NoteStyle.WARN -> Kai.WarnBg to Kai.WarnLine
        NoteStyle.ERROR -> Kai.BeforeBg to Kai.BeforeLine
        NoteStyle.OK -> Kai.AfterBg to Kai.AfterLine
    }
    Column(
        modifier
            .fillMaxWidth()
            .background(bg, Kai.NoteShape)
            .border(1.dp, line, Kai.NoteShape)
            .padding(horizontal = 14.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
        content = content,
    )
}

fun noteColor(style: NoteStyle): Color = when (style) {
    NoteStyle.INFO, NoteStyle.AI -> Kai.InfoFg
    NoteStyle.WARN -> Kai.WarnFg
    NoteStyle.ERROR -> Kai.Err
    NoteStyle.OK -> Kai.Ok
}

/**
 * .btn.primary сайта: фон и рамка --accent, текст --accent-fg, 15px / 600, отступ 11×18, скругление 10px;
 * [big] — .btn.primary.big (во всю ширину, отступ 14, 16px); неактивная — opacity .6, как :disabled.
 */
@Composable
fun PrimaryButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true, big: Boolean = false) {
    Button(
        onClick = onClick,
        enabled = enabled,
        modifier = if (big) modifier.fillMaxWidth().heightIn(min = 52.dp) else modifier.heightIn(min = 44.dp),
        shape = Kai.ButtonShape,
        border = BorderStroke(1.dp, if (enabled) Kai.Accent else Kai.Accent.copy(alpha = 0.6f)),
        colors = ButtonDefaults.buttonColors(
            containerColor = Kai.AccentButton,
            contentColor = Kai.AccentFg,
            disabledContainerColor = Kai.AccentButton.copy(alpha = 0.6f),
            disabledContentColor = Kai.AccentFg.copy(alpha = 0.6f),
        ),
        contentPadding = if (big) PaddingValues(14.dp) else PaddingValues(horizontal = 18.dp, vertical = 11.dp),
    ) { Text(text, fontWeight = FontWeight.SemiBold, fontSize = if (big) 16.sp else 15.sp) }
}

/**
 * .btn.ghost сайта: без фона, рамка 1px --line, текст --fg, 15px / 600; [filled] — обычная .btn (фон --card);
 * [compact] — кнопки .mask-bar (мин. высота 44, отступ 8×12, 14px); [danger] — удаление (--before-*).
 */
@Composable
fun GhostButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    danger: Boolean = false,
    filled: Boolean = false,
    compact: Boolean = false,
) {
    OutlinedButton(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier.heightIn(min = 44.dp),
        shape = Kai.ButtonShape,
        border = BorderStroke(1.dp, if (danger) Kai.BeforeLine else Kai.Line),
        colors = ButtonDefaults.outlinedButtonColors(
            containerColor = when {
                danger -> Kai.BeforeBg
                filled -> Kai.Card
                else -> Color.Transparent
            },
            contentColor = if (danger) Kai.Err else Kai.Fg,
            disabledContainerColor = if (filled) Kai.Card.copy(alpha = 0.6f) else Color.Transparent,
            disabledContentColor = Kai.Fg.copy(alpha = 0.6f),
        ),
        contentPadding = if (compact) PaddingValues(horizontal = 12.dp, vertical = 8.dp) else PaddingValues(horizontal = 18.dp, vertical = 11.dp),
    ) { Text(text, fontWeight = FontWeight.SemiBold, fontSize = if (compact) 14.sp else 15.sp) }
}

/**
 * .pill сайта (radius 999, отступ 4×12, 13px / 600, фон --field, рамка --line): st-ok / v-answered — --after-*;
 * st-violation / v-ignored / v-substituted — --before-*; st-risk / v-formal — --warn-* с текстом --warn-fg.
 */
@Composable
fun Badge(text: String, kind: String) {
    val (bg, line, fg) = when (kind) {
        "ok", "answered" -> Triple(Kai.AfterBg, Kai.AfterLine, Kai.Fg)
        "violation", "ignored", "substituted", "not_checked" -> Triple(Kai.BeforeBg, Kai.BeforeLine, Kai.Fg)
        "risk", "formal" -> Triple(Kai.WarnBg, Kai.WarnLine, Kai.WarnFg)
        else -> Triple(Kai.Field, Kai.Line, Kai.Fg)
    }
    Text(
        text,
        color = fg,
        fontSize = 13.sp,
        fontWeight = FontWeight.SemiBold,
        modifier = Modifier
            .background(bg, Kai.ChipShape)
            .border(1.dp, line, Kai.ChipShape)
            .padding(horizontal = 12.dp, vertical = 4.dp),
    )
}

// ---------------------------------------------------------------- системные действия
fun copyToClipboard(context: Context, label: String, text: String) {
    writeClipboardText(context.getSystemService(ClipboardManager::class.java), label, text)
}

fun shareText(context: Context, title: String, text: String) {
    val send = Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, text)
    context.startActivity(Intent.createChooser(send, title).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
}

/**
 * Открыть ссылку во внешнем браузере: Custom Tab, а если браузера с поддержкой нет — обычный ACTION_VIEW;
 * если и его некому открыть — сообщение [noBrowserMessage]. Возвращает true, если ссылка открыта.
 */
fun openUrl(context: Context, url: String, noBrowserMessage: String): Boolean {
    val uri = Uri.parse(url)
    try {
        CustomTabsIntent.Builder()
            .setDefaultColorSchemeParams(CustomTabColorSchemeParams.Builder().setToolbarColor(Kai.Bg.toArgb()).build())
            .setShowTitle(true)
            .build()
            .launchUrl(context, uri)
        return true
    } catch (e: ActivityNotFoundException) {
        Log.i("openUrl", "Custom Tab недоступен, пробую ACTION_VIEW")
    }
    return try {
        context.startActivity(Intent(Intent.ACTION_VIEW, uri).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        true
    } catch (e: ActivityNotFoundException) {
        Toast.makeText(context, noBrowserMessage, Toast.LENGTH_LONG).show()
        false
    }
}

fun toast(context: Context, text: String) = Toast.makeText(context, text, Toast.LENGTH_SHORT).show()
