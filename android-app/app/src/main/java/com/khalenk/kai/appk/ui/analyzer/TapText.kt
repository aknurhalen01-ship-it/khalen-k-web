package com.khalenk.kai.appk.ui.analyzer

import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import com.khalenk.kai.appk.pii.Masking
import com.khalenk.kai.appk.ui.theme.Kai

/**
 * Предпросмотр в режиме «Скрывать касанием»: один Text с размеченными словами; касание определяет
 * слово по позиции в макете текста (без тысяч отдельных компонентов на длинных документах).
 */
@Composable
fun TapText(tokens: List<String>, masked: Set<Int>, onTap: (Int) -> Unit, description: String) {
    val built = remember(tokens, masked) { build(tokens, masked) }
    var layout by remember { mutableStateOf<TextLayoutResult?>(null) }
    Text(
        text = built.first,
        style = MaterialTheme.typography.bodyMedium,
        color = Kai.Fg,
        onTextLayout = { layout = it },
        modifier = Modifier
            .semantics { contentDescription = description }
            .pointerInput(built) {
                detectTapGestures { pos ->
                    val l = layout ?: return@detectTapGestures
                    val offset = l.getOffsetForPosition(pos)
                    val starts = built.second
                    var lo = 0
                    var hi = starts.size - 1
                    var found = -1
                    while (lo <= hi) {
                        val mid = (lo + hi) / 2
                        if (starts[mid] <= offset) {
                            found = mid
                            lo = mid + 1
                        } else {
                            hi = mid - 1
                        }
                    }
                    if (found >= 0) onTap(found)
                }
            },
    )
}

/** Текст для показа и начало каждого токена в нём. */
private fun build(tokens: List<String>, masked: Set<Int>): Pair<AnnotatedString, IntArray> {
    val starts = IntArray(tokens.size)
    val text = buildAnnotatedString {
        tokens.forEachIndexed { i, tok ->
            starts[i] = length
            when {
                i in masked -> withStyle(SpanStyle(background = Kai.WarnBg, color = Kai.WarnFg, fontWeight = FontWeight.SemiBold)) {
                    append(Masking.MASK)
                }
                Masking.isLabel(tok) -> withStyle(SpanStyle(background = Kai.InfoBg, color = Kai.InfoFg)) { append(tok) }
                Masking.isWord(tok) -> withStyle(SpanStyle(color = Kai.Fg)) { append(tok) }
                else -> append(tok)
            }
        }
    }
    return text to starts
}
