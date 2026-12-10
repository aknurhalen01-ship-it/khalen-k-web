@file:OptIn(ExperimentalLayoutApi::class)

package com.khalenk.kai.appk.ui.analyzer

import android.content.Context
import android.net.Uri
import android.util.Log
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Favorite
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.khalenk.kai.appk.R
import com.khalenk.kai.appk.ai.Prompts
import com.khalenk.kai.appk.ai.ReportRenderer
import com.khalenk.kai.appk.ui.components.Badge
import com.khalenk.kai.appk.ui.components.GhostButton
import com.khalenk.kai.appk.ui.components.KaiCard
import com.khalenk.kai.appk.ui.components.Note
import com.khalenk.kai.appk.ui.components.NoteStyle
import com.khalenk.kai.appk.ui.components.PrimaryButton
import com.khalenk.kai.appk.ui.components.copyToClipboard
import com.khalenk.kai.appk.ui.components.openUrl
import com.khalenk.kai.appk.ui.components.shareText
import com.khalenk.kai.appk.ui.components.toast
import com.khalenk.kai.appk.ui.theme.Kai
import java.io.IOException
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Результат — как renderResult() / renderAiResult() сайта khalen-k.com:
 *  • .note.ok-note «💾 Разбор сохранён…» (на телефоне — в локальный архив «Мои разборы»);
 *  • карточка «🧪 Прогон и проверки ИИ»: сценарий, предмет спора, семь проверок (.check-item с цветной левой
 *    полосой и .pill статуса), матрица требований;
 *  • карточка «🤖 Разбор ИИ…»: маркировка .ai-mark по ст. 21 Закона РК № 230-VIII, классификация, правовой разбор,
 *    нормы (.art-card со ссылкой на adilet.zan.kz), «Скопировать весь разбор» / «Скачать разбор (.txt)», модель;
 *  • карточка проекта документа: подсказка про [поля], моноширинный .draft, дисклеймер «⚖️ Важно: …»,
 *    «Скопировать текст» / «Скачать .txt» / «Новый разбор».
 * Только на телефоне: «Поделиться», экспорт в .md и благодарность с кнопкой «Поддержать проект».
 */
@Composable
fun ResultContent(run: RunState.Done, onNew: () -> Unit, onDonate: (() -> Unit)?) {
    val r = run.result
    val lang = run.lang
    val context = LocalContext.current
    val copied = stringResource(R.string.copied)
    val base = "K-Ai-APPK-" + SimpleDateFormat("yyyy-MM-dd-HHmm", Locale.ROOT).format(Date())
    val exported = stringResource(R.string.exported)
    val failed = stringResource(R.string.export_failed)
    val saveAll = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("text/plain")) { uri ->
        uri?.let { toast(context, if (writeTo(context, it, run.text)) exported else failed) }
    }
    val saveDraft = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("text/plain")) { uri ->
        uri?.let { toast(context, if (writeTo(context, it, r.draftDocument)) exported else failed) }
    }

    Note(NoteStyle.OK) {
        Text(stringResource(R.string.r_saved), color = Kai.Fg, style = MaterialTheme.typography.bodySmall)
    }

    // ---------------------------------------------------------------- 🧪 Прогон и проверки ИИ
    KaiCard(line = Kai.AfterLine, modifier = Modifier.testTag("ai_run")) {
        H2("🧪 " + stringResource(R.string.r_run_title))
        Text(
            stringResource(
                when (run.scenario) {
                    "response_only" -> R.string.ai_scenario_response_only
                    "from_scratch" -> R.string.ai_scenario_from_scratch
                    else -> R.string.ai_scenario_both
                },
            ),
            color = Kai.Muted,
            style = MaterialTheme.typography.bodySmall,
        )
        H3(stringResource(R.string.r_subject))
        Text(r.subject.ifEmpty { "—" }, style = MaterialTheme.typography.bodyLarge)
        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            r.checks.forEach { c -> CheckItem(ReportRenderer.checkLabel(lang, c.check), ReportRenderer.statusLabel(lang, c.status), c.status, c.finding) }
        }
        if (r.demandMatrix.isNotEmpty()) {
            H3(stringResource(R.string.r_matrix))
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                r.demandMatrix.forEachIndexed { i, m ->
                    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        FlowRow2 {
                            Text("${i + 1}. ${m.demand}", fontWeight = FontWeight.Bold, fontSize = 14.sp, modifier = Modifier.weight(1f, fill = false))
                            Badge(ReportRenderer.verdictLabel(lang, m.verdict), m.verdict)
                        }
                        if (m.response.isNotEmpty()) {
                            Text("${stringResource(R.string.r_answer)}: ${m.response}", color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }
        }
    }

    // ---------------------------------------------------------------- 🤖 Разбор ИИ
    KaiCard(line = Kai.AfterLine, modifier = Modifier.testTag("ai_card")) {
        H2("🤖 " + stringResource(R.string.ai_title))
        AiMark()
        H3(stringResource(R.string.r_class))
        ClassLine(stringResource(R.string.r_category), r.classification.category)
        ClassLine(stringResource(R.string.r_branch), r.classification.branch)
        ClassLine(stringResource(R.string.r_section), r.classification.adiletSection)
        H3(stringResource(R.string.r_analysis))
        SelectionContainer { Text(r.analysis, style = MaterialTheme.typography.bodyLarge) }
        H3(stringResource(R.string.r_articles))
        val noBrowser = stringResource(R.string.no_browser)
        val openLabel = stringResource(R.string.r_open_adilet)
        Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            r.articles.forEach { a ->
                Column(
                    Modifier
                        .fillMaxWidth()
                        .background(Kai.Field, Kai.ButtonShape)
                        .border(1.dp, Kai.Line, Kai.ButtonShape)
                        .padding(horizontal = 14.dp, vertical = 12.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Text(a.article, color = Kai.Fg, fontWeight = FontWeight.Bold, fontSize = 14.sp)
                    Text(a.actName, color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
                    Text(a.violationReason, style = MaterialTheme.typography.bodyMedium)
                    Text(
                        openLabel,
                        color = Kai.Link,
                        textDecoration = TextDecoration.Underline,
                        style = MaterialTheme.typography.bodyMedium,
                        modifier = Modifier
                            .clip(Kai.ButtonShape)
                            .clickable { openUrl(context, a.adiletUrl, noBrowser) }
                            .padding(vertical = 4.dp),
                    )
                }
            }
        }
        FlowRow2 {
            PrimaryButton(stringResource(R.string.r_copy_all), { copyToClipboard(context, "K-Ai APPK", run.text); toast(context, copied) })
            GhostButton(stringResource(R.string.r_download_all), { saveAll.launch("$base.txt") }, filled = true)
        }
        Text(stringResource(R.string.r_model, run.model), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
    }

    // ---------------------------------------------------------------- Проект документа
    KaiCard(modifier = Modifier.testTag("draft_card")) {
        H2(
            stringResource(
                when (run.target) {
                    Prompts.Target.SMAS -> R.string.r_draft_claim
                    Prompts.Target.APPLICATION -> R.string.r_draft_application
                    Prompts.Target.COMPLAINT -> R.string.r_draft_complaint
                },
            ),
        )
        Text(stringResource(R.string.r_fill_note), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
        SelectionContainer {
            Text(
                r.draftDocument,
                fontFamily = FontFamily.Monospace,
                fontSize = 14.sp,
                lineHeight = 21.7.sp,
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(max = 520.dp)
                    .background(Kai.Field, Kai.ButtonShape)
                    .border(1.dp, Kai.Line, Kai.ButtonShape)
                    .verticalScroll(rememberScrollState())
                    .padding(16.dp)
                    .testTag("draft"),
            )
        }
        Text(Prompts.SOURCES[lang] ?: Prompts.SOURCES.getValue("ru"), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
        DraftDisclaimer()
        val shareTitle = stringResource(R.string.btn_share_send)
        FlowRow2 {
            PrimaryButton(stringResource(R.string.btn_copy_text), { copyToClipboard(context, "K-Ai APPK", r.draftDocument); toast(context, copied) })
            GhostButton(stringResource(R.string.r_download), { saveDraft.launch("$base.txt") }, filled = true)
            GhostButton(shareTitle, { shareText(context, shareTitle, r.draftDocument) }, filled = true)
            GhostButton(stringResource(R.string.btn_new_analysis), onNew, Modifier.testTag("new_analysis"))
        }
    }

    ExportActions(text = run.text, markdown = run.markdown)
    onDonate?.let { ThanksCard(it) }
}

/** h2 сайта: 18px / bold. */
@Composable
private fun H2(text: String) {
    Text(text, style = MaterialTheme.typography.titleMedium, color = Kai.Fg)
}

/** h3 сайта: 15px / bold, отступ сверху 18px (здесь — за счёт промежутка карточки). */
@Composable
private fun H3(text: String) {
    Text(text, style = MaterialTheme.typography.titleSmall, color = Kai.Fg, modifier = Modifier.padding(top = 8.dp))
}

/** .ai-mark: фон --before-bg, рамка --before-line, скругление 10px, отступ 8×12, 13px. */
@Composable
fun AiMark() {
    Text(
        stringResource(R.string.ai_mark),
        color = Kai.Fg,
        fontSize = 13.sp,
        lineHeight = 19.5.sp,
        modifier = Modifier
            .fillMaxWidth()
            .background(Kai.BeforeBg, Kai.ButtonShape)
            .border(1.dp, Kai.BeforeLine, Kai.ButtonShape)
            .padding(horizontal = 12.dp, vertical = 8.dp)
            .testTag("ai_mark"),
    )
}

/** .note.draft-disclaimer: --warn-*, левая полоса 5px, «⚖️ <b>Важно:</b> …». */
@Composable
private fun DraftDisclaimer() {
    val text = stringResource(R.string.r_disclaimer)
    val i = text.indexOf(':')
    Row(
        Modifier
            .fillMaxWidth()
            .height(IntrinsicSize.Min)
            .clip(Kai.NoteShape)
            .background(Kai.WarnBg)
            .border(1.dp, Kai.WarnLine, Kai.NoteShape),
    ) {
        Box(
            Modifier
                .width(5.dp)
                .fillMaxHeight()
                .background(Kai.WarnLine),
        )
        Text(
            buildAnnotatedString {
                append("⚖️ ")
                withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(text.substring(0, i + 1)) }
                append(text.substring(i + 1))
            },
            color = Kai.WarnFg,
            style = MaterialTheme.typography.bodyMedium,
            modifier = Modifier.padding(horizontal = 14.dp, vertical = 12.dp),
        )
    }
}

/** .check-item: фон --field, рамка --line, левая полоса 4px цвета статуса, заголовок и .pill справа. */
@Composable
private fun CheckItem(label: String, status: String, kind: String, finding: String) {
    val stripe = when (kind) {
        "violation" -> Kai.Err
        "risk" -> Kai.WarnLine
        "ok" -> Kai.Ok
        else -> Kai.Line
    }
    Row(
        Modifier
            .fillMaxWidth()
            .height(IntrinsicSize.Min)
            .clip(Kai.ButtonShape)
            .background(Kai.Field)
            .border(1.dp, Kai.Line, Kai.ButtonShape),
    ) {
        Box(
            Modifier
                .width(4.dp)
                .fillMaxHeight()
                .background(stripe),
        )
        Column(Modifier.padding(horizontal = 12.dp, vertical = 10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            FlowRow2 {
                Text(label, fontWeight = FontWeight.Bold, fontSize = 14.sp, modifier = Modifier.weight(1f, fill = false))
                Badge(status, kind)
            }
            if (finding.isNotEmpty()) Text(finding, fontSize = 14.sp, lineHeight = 21.sp)
        }
    }
}

/** dl.ai-class на телефоне (одна колонка): dt — --muted, dd — 600. */
@Composable
private fun ClassLine(label: String, value: String) {
    Column {
        Text(label, color = Kai.Muted, fontSize = 14.sp)
        Text(value.ifEmpty { "—" }, fontWeight = FontWeight.SemiBold, fontSize = 14.sp)
    }
}

/** .btn-row / .check-head: элементы в ряд с переносом, промежуток 10px / 6px. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun FlowRow2(content: @Composable androidx.compose.foundation.layout.FlowRowScope.() -> Unit) {
    FlowRow(
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
        content = content,
    )
}

/** Дополнительно на телефоне: весь разбор целиком (копировать / поделиться) и экспорт в .txt / .md. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ExportActions(text: String, markdown: String, draft: String? = null) {
    val context = LocalContext.current
    val copied = stringResource(R.string.copied)
    val exported = stringResource(R.string.exported)
    val failed = stringResource(R.string.export_failed)
    val shareTitle = stringResource(R.string.btn_share)
    val txt = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("text/plain")) { uri ->
        uri?.let { toast(context, if (writeTo(context, it, text)) exported else failed) }
    }
    val md = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("text/markdown")) { uri ->
        uri?.let { toast(context, if (writeTo(context, it, markdown)) exported else failed) }
    }
    val base = "K-Ai-APPK-" + SimpleDateFormat("yyyy-MM-dd-HHmm", Locale.ROOT).format(Date())
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        draft?.let { d -> GhostButton(stringResource(R.string.btn_copy_text), { copyToClipboard(context, "K-Ai APPK", d); toast(context, copied) }) }
        GhostButton(stringResource(R.string.btn_copy_all), { copyToClipboard(context, "K-Ai APPK", text); toast(context, copied) })
        GhostButton(shareTitle, { shareText(context, shareTitle, text) })
        GhostButton(stringResource(R.string.btn_export_txt), { txt.launch("$base.txt") })
        GhostButton(stringResource(R.string.btn_export_md), { md.launch("$base.md") })
    }
}

private fun writeTo(context: Context, uri: Uri, content: String): Boolean = try {
    context.contentResolver.openOutputStream(uri, "wt")?.use { it.write(content.toByteArray(Charsets.UTF_8)) } != null
} catch (e: IOException) {
    Log.w("Export", "Не удалось записать файл", e)
    false
} catch (e: SecurityException) {
    Log.w("Export", "Нет доступа к файлу", e)
    false
}

/** Карточка благодарности под результатом (только если «Поддержать проект» не отключён в version.json). */
@Composable
fun ThanksCard(onDonate: () -> Unit) {
    Note(NoteStyle.INFO) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Outlined.Favorite, contentDescription = null, tint = Kai.Err, modifier = Modifier.size(18.dp))
            Spacer(Modifier.width(8.dp))
            Text(stringResource(R.string.thanks_card), color = Kai.InfoFg, style = MaterialTheme.typography.bodySmall, modifier = Modifier.weight(1f))
        }
        TextButton(onClick = onDonate) { Text(stringResource(R.string.donate_chip), color = Kai.Link) }
    }
}
