package com.khalenk.kai.appk.ui.analyzer

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.height
import androidx.compose.material.icons.outlined.PictureAsPdf
import androidx.compose.material.icons.outlined.UploadFile
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.withStyle
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.foundation.text.selection.TextSelectionColors
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CheckboxDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MenuAnchorType
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.sp
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.unit.dp
import com.khalenk.kai.appk.R
import com.khalenk.kai.appk.ai.Prompts
import com.khalenk.kai.appk.ai.Stage
import com.khalenk.kai.appk.ui.KeyReason
import com.khalenk.kai.appk.ui.components.GhostButton
import com.khalenk.kai.appk.ui.components.KaiCard
import com.khalenk.kai.appk.ui.components.Note
import com.khalenk.kai.appk.ui.components.NoteStyle
import com.khalenk.kai.appk.ui.components.PrimaryButton
import com.khalenk.kai.appk.ui.components.SafeClipboard
import com.khalenk.kai.appk.ui.components.toast
import com.khalenk.kai.appk.ui.theme.Kai
import kotlinx.coroutines.delay

/**
 * Цвета всех полей ввода: явно заданы текст, подсказки (#64748B), метки, фон контейнера и рамки во всех
 * состояниях (фокус / без фокуса / отключено / ошибка) — ни одно состояние не берёт системный светлый цвет.
 */
@Composable
fun fieldColors() = OutlinedTextFieldDefaults.colors(
    focusedTextColor = Kai.Fg,
    unfocusedTextColor = Kai.Fg,
    disabledTextColor = Kai.Muted,
    errorTextColor = Kai.Fg,
    focusedContainerColor = Kai.Field,
    unfocusedContainerColor = Kai.Field,
    disabledContainerColor = Kai.Field,
    errorContainerColor = Kai.Field,
    cursorColor = Kai.Accent,
    errorCursorColor = Kai.Err,
    selectionColors = TextSelectionColors(handleColor = Kai.Accent, backgroundColor = Kai.Accent.copy(alpha = 0.4f)),
    focusedBorderColor = Kai.Accent,
    unfocusedBorderColor = Kai.Line,
    disabledBorderColor = Kai.Line,
    errorBorderColor = Kai.Err,
    focusedLabelColor = Kai.InfoFg,
    unfocusedLabelColor = Kai.Muted,
    disabledLabelColor = Kai.Placeholder,
    errorLabelColor = Kai.Err,
    focusedPlaceholderColor = Kai.Placeholder,
    unfocusedPlaceholderColor = Kai.Placeholder,
    disabledPlaceholderColor = Kai.Placeholder,
    errorPlaceholderColor = Kai.Placeholder,
    focusedSupportingTextColor = Kai.Muted,
    unfocusedSupportingTextColor = Kai.Muted,
    focusedLeadingIconColor = Kai.Muted,
    unfocusedLeadingIconColor = Kai.Muted,
    focusedTrailingIconColor = Kai.Muted,
    unfocusedTrailingIconColor = Kai.Muted,
)

/**
 * Главный экран (v1.0.7) — копия блока «ИИ-анализатор отписок (АППК РК)» с khalen-k.com (index.html, #view-lawyer):
 * заголовок и плашка «Режим ИИ (Google Gemini) · Zero-PII.», затем три карточки:
 *  1. «Ваше исходное заявление (обращение)» — PDF или текст;
 *  2. «Ответ госоргана» — PDF или текст, «Ваше ФИО…» и зелёная плашка «Персональные данные очищены…»;
 *  3. «Детали» — госорган, даты, «Что готовим», подсказка о номере ответа, предпросмотр (открыт), согласие № 94-V,
 *     кнопка «Проанализировать отписку» и строка сообщений под ней.
 * Ниже — карточка «Анализ…» с реальными этапами, отказ по тематике или ошибка; готовый результат — отдельным экраном.
 */
@Composable
fun AnalyzerScreen(
    state: AnalyzerState,
    vm: AnalyzerViewModel,
    onKeyNeeded: (KeyReason, List<String>) -> Unit,
    onDonate: (() -> Unit)?,
) {
    val context = LocalContext.current
    var lastDoc by remember { mutableStateOf(DocKind.RESPONSE) }
    var showPreview by rememberSaveable { mutableStateOf(true) }

    state.notice?.let { n ->
        val text = noticeText(n)
        LaunchedEffect(n.id) {
            toast(context, text)
            vm.noticeShown()
        }
    }
    val run = state.run
    if (run is RunState.Error) {
        val reason = when (run.kind) {
            ErrorKind.SHARED_LIMIT -> KeyReason.SHARED_LIMIT
            ErrorKind.AUTH -> KeyReason.KEY_REJECTED
            ErrorKind.NO_CREDENTIAL -> KeyReason.NO_KEY
            else -> null
        }
        if (reason != null) LaunchedEffect(run) { onKeyNeeded(reason, run.details) }
    }
    val hasText = state.app.raw.isNotBlank() || state.resp.raw.isNotBlank()

    // main { padding: 24px 16px 32px }, между карточками — .card { margin-top: 16px }
    Column(
        Modifier
            .verticalScroll(rememberScrollState())
            .padding(start = 16.dp, end = 16.dp, top = 16.dp, bottom = 32.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        if (run is RunState.Done) {
            ResultContent(run, onNew = vm::dismissResult, onDonate = onDonate)
            return@Column
        }

        // ---------------------------------------------------------------- .hero: h1 «… <span class=muted>(АППК РК)</span>» + p.muted
        // v1.0.8: как law.title + law.titleCode сайта — «K-Ai APPK — ИИ-анализатор отписок (АППК РК)»
        Column(verticalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.testTag("hero")) {
            Text(
                buildAnnotatedString {
                    append(stringResource(R.string.law_title))
                    append(" ")
                    withStyle(SpanStyle(color = Kai.Muted, fontWeight = FontWeight.Normal)) { append(stringResource(R.string.law_title_code)) }
                },
                color = Kai.Fg,
                style = MaterialTheme.typography.headlineSmall,
            )
            Text(stringResource(R.string.law_subtitle), color = Kai.Muted, style = MaterialTheme.typography.bodyLarge)
        }
        // #law-mode.note.law-mode.ai-mode: зелёная плашка (--after-bg / --after-line), текст --info-fg, «<b>…</b> …»
        Note(NoteStyle.AI, Modifier.testTag("law_mode")) {
            Text(
                buildAnnotatedString {
                    withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(stringResource(R.string.law_ai_title)) }
                    append(" ")
                    append(stringResource(R.string.law_ai_text))
                },
                color = Kai.InfoFg,
                style = MaterialTheme.typography.bodyMedium,
            )
        }
        if (state.locked) {
            Note(NoteStyle.ERROR) { Text(stringResource(R.string.locked_short), color = Kai.Err) }
        }

        // ---------------------------------------------------------------- 1. Ваше исходное заявление
        KaiCard {
            StepTitle(1, stringResource(R.string.app_title), stringResource(R.string.app_note))
            Text(stringResource(R.string.app_hint), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
            Text(stringResource(R.string.app_scratch_hint), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
            DocInput(
                kind = DocKind.APPLICATION,
                textLabel = stringResource(R.string.app_text_label),
                placeholder = stringResource(R.string.app_ph),
                doc = state.app,
                vm = vm,
            )
        }

        // ---------------------------------------------------------------- 2. Ответ госоргана + ФИО + плашка
        KaiCard {
            StepTitle(2, stringResource(R.string.resp_title), stringResource(R.string.resp_note))
            DocInput(
                kind = DocKind.RESPONSE,
                textLabel = stringResource(R.string.resp_text_label),
                placeholder = stringResource(R.string.resp_ph),
                doc = state.resp,
                vm = vm,
            )
            FieldLabel(stringResource(R.string.own_label), stringResource(R.string.own_note))
            OutlinedTextField(
                value = state.ownName,
                onValueChange = vm::setOwnName,
                modifier = Modifier
                    .fillMaxWidth()
                    .testTag("own_name"),
                singleLine = true,
                placeholder = { Text(stringResource(R.string.own_ph)) },
                shape = Kai.ButtonShape,
                textStyle = MaterialTheme.typography.bodyLarge,
                colors = fieldColors(),
            )
            // #pii-banner.note.pii — как на сайте: виден, только когда что-то заменено
            if (hasText) PiiSummary(state)
        }

        // ---------------------------------------------------------------- 3. Детали, предпросмотр, согласие, запуск
        KaiCard {
            StepTitle(3, stringResource(R.string.details_title), stringResource(R.string.details_note))
            DetailsFields(state, vm)
            Text(stringResource(R.string.number_note), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)

            // <details class="preview" open>: рамка --line, фон --field, скругление 12px;
            // summary 14px / 600 «Предпросмотр текста после очистки <span class=muted>(именно это увидит ИИ)</span>»
            Column(
                Modifier
                    .fillMaxWidth()
                    .clip(Kai.NoteShape)
                    .background(Kai.Field)
                    .border(1.dp, Kai.Line, Kai.NoteShape)
                    .testTag("preview"),
            ) {
                Row(
                    Modifier
                        .fillMaxWidth()
                        .clickable { showPreview = !showPreview }
                        .padding(horizontal = 14.dp, vertical = 12.dp)
                        .testTag("check_text"),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        buildAnnotatedString {
                            append(if (showPreview) "▾ " else "▸ ")
                            append(stringResource(R.string.preview_title))
                            append(" ")
                            withStyle(SpanStyle(color = Kai.Muted, fontWeight = FontWeight.Normal)) { append(stringResource(R.string.preview_note)) }
                        },
                        color = Kai.Fg,
                        fontWeight = FontWeight.SemiBold,
                        fontSize = 14.sp,
                    )
                }
                if (showPreview) {
                    Column(
                        Modifier.padding(start = 14.dp, end = 14.dp, bottom = 14.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Text(stringResource(R.string.mask_hint), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
                        MaskToolbar(state, vm, lastDoc)
                        if (state.tapMode) {
                            Text(stringResource(R.string.tap_hint), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
                        }
                        if (!hasText) {
                            Text(stringResource(R.string.preview_empty), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
                        } else {
                            PreviewPart(stringResource(R.string.preview_app_clean), stringResource(R.string.preview_app_none), DocKind.APPLICATION, state, vm) { lastDoc = it }
                            DashedDivider()
                            PreviewPart(stringResource(R.string.preview_resp_clean), stringResource(R.string.preview_empty), DocKind.RESPONSE, state, vm) { lastDoc = it }
                        }
                    }
                }
            }
            // согласие по Закону РК № 94-V — обязательное, изначально пустое (рамка .consent-strong сайта)
            ConsentBox(state.consent, vm::setConsent)
            if (state.consent && hasText && !state.locked) {
                Text(
                    stringResource(R.string.analyze_ready),
                    color = Kai.InfoFg,
                    fontWeight = FontWeight.SemiBold,
                    style = MaterialTheme.typography.bodySmall,
                    modifier = Modifier.testTag("analyze_hint"),
                )
            }
            // .btn.primary.big: во всю ширину, margin-top 20px, padding 14px, 16px; :disabled — opacity .6
            PrimaryButton(
                stringResource(R.string.btn_analyze),
                vm::analyze,
                Modifier
                    .padding(top = 10.dp)
                    .testTag("analyze"),
                enabled = state.canAnalyze,
                big = true,
            )
            // p.msg: 14px, --err
            state.formMessage?.let { m ->
                Text(
                    stringResource(
                        when (m) {
                            FormMessage.NEED_CONSENT -> R.string.law_need_consent
                            FormMessage.NEED_EITHER -> R.string.law_need_either
                            FormMessage.RECHECK -> R.string.law_recheck
                        },
                    ),
                    color = Kai.Err,
                    style = MaterialTheme.typography.bodyMedium,
                    modifier = Modifier.testTag("law_msg"),
                )
            }
        }

        when (run) {
            is RunState.Running -> RunningCard(run, onCancel = vm::cancel)
            // как renderOutOfScope() сайта: «⚖️ scope.title», notice сервера = scope_area_<area> + " " + law_out_of_scope,
            // серая строка scope.inScope и кнопка «Новый разбор»; разбора и проекта нет, в архив ничего не сохраняется
            // .card.scope-card: --warn-bg / --warn-line / --warn-fg
            is RunState.OutOfScope -> KaiCard(Modifier.testTag("scope_card"), background = Kai.WarnBg, line = Kai.WarnLine) {
                Text("⚖️ " + stringResource(R.string.scope_title), color = Kai.WarnFg, style = MaterialTheme.typography.titleMedium)
                Text(
                    outOfScopeText(run.area) + " " + stringResource(R.string.scope_text),
                    color = Kai.WarnFg,
                    style = MaterialTheme.typography.bodyLarge,
                    modifier = Modifier.testTag("scope_notice"),
                )
                Text(stringResource(R.string.scope_in_scope), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
                GhostButton(stringResource(R.string.btn_new_analysis), vm::dismissResult, filled = true)
            }
            is RunState.Error -> ErrorCard(run, onKeyNeeded)
            else -> Unit
        }
        Spacer(Modifier.heightIn(min = 24.dp))
    }
}

/**
 * h2 карточки шага, как на сайте: кружок .step (26px, --accent, 13px) + заголовок 18px / bold
 * + <small class="muted"> (13px, обычный вес) в той же строке.
 */
@Composable
private fun StepTitle(n: Int, text: String, note: String) {
    Row(verticalAlignment = Alignment.Top, modifier = Modifier.padding(bottom = 4.dp)) {
        Box(
            Modifier
                .padding(top = 0.dp)
                .size(26.dp)
                .background(Kai.Accent, CircleShape),
            contentAlignment = Alignment.Center,
        ) {
            Text(n.toString(), color = Kai.AccentFg, fontSize = 13.sp)
        }
        Spacer(Modifier.width(10.dp))
        Text(
            buildAnnotatedString {
                append(text)
                append(" ")
                withStyle(SpanStyle(color = Kai.Muted, fontWeight = FontWeight.Normal, fontSize = 13.sp)) { append(note) }
            },
            color = Kai.Fg,
            style = MaterialTheme.typography.titleMedium,
        )
    }
}

/** <label> сайта: 13px, --muted; необязательная <small class="muted"> приписка. */
@Composable
private fun FieldLabel(text: String, note: String? = null) {
    Text(
        if (note == null) text else "$text $note",
        color = Kai.Muted,
        fontSize = 13.sp,
        modifier = Modifier.padding(top = 4.dp),
    )
}

/** Пунктирная линия между частями предпросмотра (.preview-part + .preview-part: border-top 1px dashed --line). */
@Composable
private fun DashedDivider() {
    Box(
        Modifier
            .fillMaxWidth()
            .height(1.dp)
            .drawBehind {
                drawLine(
                    color = Kai.Line,
                    start = Offset(0f, 0f),
                    end = Offset(size.width, 0f),
                    strokeWidth = 1.dp.toPx(),
                    pathEffect = PathEffect.dashPathEffect(floatArrayOf(4.dp.toPx(), 3.dp.toPx())),
                )
            },
    )
}

/** .drop сайта: рамка 1.5px dashed --line, скругление 12px, фон --field, отступ 18px, иконка документа 34px --accent. */
private fun Modifier.dashedBorder(): Modifier = drawBehind {
    val stroke = 1.5.dp.toPx()
    val r = 12.dp.toPx()
    drawRoundRect(
        color = Kai.Line,
        topLeft = Offset(stroke / 2, stroke / 2),
        size = Size(size.width - stroke, size.height - stroke),
        cornerRadius = CornerRadius(r, r),
        style = Stroke(width = stroke, pathEffect = PathEffect.dashPathEffect(floatArrayOf(6.dp.toPx(), 4.dp.toPx()))),
    )
}

/**
 * Ввод одного документа, как .drop + textarea на сайте: «Загрузите PDF» (текст извлекается на телефоне),
 * всегда видимое поле «или вставьте текст …» с примером-подсказкой и «Вставить текст из буфера» (только телефон).
 */
@Composable
private fun DocInput(kind: DocKind, textLabel: String, placeholder: String, doc: DocState, vm: AnalyzerViewModel) {
    val context = LocalContext.current
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri -> uri?.let { vm.loadPdf(kind, it) } }
    Row(
        Modifier
            .fillMaxWidth()
            .clip(Kai.NoteShape)
            .background(Kai.Field)
            .dashedBorder()
            .clickable(enabled = doc.pdfProgress == null) { picker.launch(arrayOf("application/pdf")) }
            .padding(18.dp)
            .testTag("pdf_${kind.name}"),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Outlined.UploadFile, contentDescription = null, tint = Kai.Accent, modifier = Modifier.size(34.dp))
        Spacer(Modifier.width(14.dp))
        Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(stringResource(R.string.drop_title), color = Kai.Fg, fontWeight = FontWeight.Bold, fontSize = 15.sp)
            Text(stringResource(R.string.drop_note), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
        }
    }
    doc.pdfProgress?.let { (done, total) ->
        Row(verticalAlignment = Alignment.CenterVertically) {
            CircularProgressIndicator(modifier = Modifier.size(18.dp), strokeWidth = 2.dp, color = Kai.Accent)
            Spacer(Modifier.width(10.dp))
            Text(stringResource(R.string.pdf_reading), color = Kai.Fg, style = MaterialTheme.typography.bodyMedium)
        }
        if (total > 0) {
            LinearProgressIndicator(progress = { done / total.toFloat() }, modifier = Modifier.fillMaxWidth(), color = Kai.Accent, trackColor = Kai.Line)
            Text(stringResource(R.string.pdf_progress, done, total), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
        } else {
            LinearProgressIndicator(modifier = Modifier.fillMaxWidth(), color = Kai.Accent, trackColor = Kai.Line)
        }
    }
    when (val n = doc.pdfNote) {
        is PdfNote.Loaded -> Note(if (n.partlyScanned) NoteStyle.WARN else NoteStyle.OK) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Outlined.PictureAsPdf, null, tint = if (n.partlyScanned) Kai.WarnFg else Kai.Ok, modifier = Modifier.size(18.dp))
                Spacer(Modifier.width(8.dp))
                Text(
                    pluralStringResource(R.plurals.pdf_loaded, n.pages, n.pages) +
                        if (n.partlyScanned) " " + stringResource(R.string.pdf_partly_scan) else "",
                    color = if (n.partlyScanned) Kai.WarnFg else Kai.Ok,
                    style = MaterialTheme.typography.bodySmall,
                )
            }
        }
        is PdfNote.Scan -> Note(NoteStyle.WARN) { Text(stringResource(R.string.pdf_scan), color = Kai.WarnFg, style = MaterialTheme.typography.bodySmall) }
        PdfNote.Encrypted -> Note(NoteStyle.ERROR) { Text(stringResource(R.string.pdf_encrypted), color = Kai.Err, style = MaterialTheme.typography.bodySmall) }
        is PdfNote.Failed -> Note(NoteStyle.ERROR) { Text(stringResource(R.string.pdf_failed, n.reason), color = Kai.Err, style = MaterialTheme.typography.bodySmall) }
        null -> Unit
    }
    FieldLabel(textLabel)
    // textarea: padding 11×12, скругление 10px, рамка --line, фон --field, 16px, min-height 110px
    OutlinedTextField(
        value = doc.raw,
        onValueChange = { vm.setRaw(kind, it) },
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(min = 110.dp)
            .testTag("raw_${kind.name}"),
        placeholder = { Text(placeholder, style = MaterialTheme.typography.bodyLarge) },
        textStyle = MaterialTheme.typography.bodyLarge,
        shape = Kai.ButtonShape,
        minLines = 4,
        maxLines = 12,
        colors = fieldColors(),
    )
    GhostButton(
        stringResource(R.string.btn_paste_clipboard),
        { vm.pasteText(kind, SafeClipboard.readPlainText(context)) },
        Modifier
            .fillMaxWidth()
            .testTag("paste_${kind.name}"),
    )
}

/** .grid2 сайта: «Госорган», «Дата вашего обращения», «Дата ответа», «Что готовим» (выпадающий список). */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DetailsFields(state: AnalyzerState, vm: AnalyzerViewModel) {
    // на телефоне .grid2 — одна колонка (max-width: 600px): label над полем, поле 16px, скругление 10px
    FieldLabel(stringResource(R.string.f_organ))
    OutlinedTextField(
        value = state.authority, onValueChange = vm::setAuthority, modifier = Modifier.fillMaxWidth(),
        placeholder = { Text(stringResource(R.string.f_organ_ph)) },
        singleLine = true, colors = fieldColors(), shape = Kai.ButtonShape, textStyle = MaterialTheme.typography.bodyLarge,
    )
    FieldLabel(stringResource(R.string.f_appeal))
    OutlinedTextField(
        value = state.appealDate, onValueChange = vm::setAppealDate, modifier = Modifier.fillMaxWidth(),
        placeholder = { Text("ДД.ММ.ГГГГ") },
        singleLine = true, colors = fieldColors(), shape = Kai.ButtonShape, textStyle = MaterialTheme.typography.bodyLarge,
    )
    FieldLabel(stringResource(R.string.f_response))
    OutlinedTextField(
        value = state.responseDate, onValueChange = vm::setResponseDate, modifier = Modifier.fillMaxWidth(),
        placeholder = { Text("ДД.ММ.ГГГГ") },
        singleLine = true, colors = fieldColors(), shape = Kai.ButtonShape, textStyle = MaterialTheme.typography.bodyLarge,
    )
    FieldLabel(stringResource(R.string.f_target))
    val options = listOf(
        Prompts.Target.COMPLAINT to stringResource(R.string.opt_complaint),
        Prompts.Target.SMAS to stringResource(R.string.opt_claim),
        Prompts.Target.APPLICATION to stringResource(R.string.opt_application),
    )
    var open by remember { mutableStateOf(false) }
    ExposedDropdownMenuBox(expanded = open, onExpandedChange = { open = it }) {
        OutlinedTextField(
            value = options.first { it.first == state.target }.second,
            onValueChange = {},
            readOnly = true,
            shape = Kai.ButtonShape,
            textStyle = MaterialTheme.typography.bodyLarge,
            trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(expanded = open) },
            modifier = Modifier
                .fillMaxWidth()
                .menuAnchor(MenuAnchorType.PrimaryNotEditable)
                .testTag("target"),
            colors = fieldColors(),
        )
        ExposedDropdownMenu(expanded = open, onDismissRequest = { open = false }, containerColor = Kai.Card) {
            options.forEach { (t, label) ->
                val off = t == Prompts.Target.SMAS && state.smasDisabled
                DropdownMenuItem(
                    text = {
                        Text(
                            if (off) "$label — ${stringResource(R.string.smas_badge)}" else label,
                            color = when {
                                off -> Kai.Muted
                                t == state.target -> Kai.InfoFg
                                else -> Kai.Fg
                            },
                        )
                    },
                    enabled = !off,
                    onClick = {
                        vm.setTarget(t)
                        open = false
                    },
                    modifier = Modifier.testTag("target_${t.key}"),
                )
            }
        }
    }
    if (state.smasDisabled) {
        Text(
            stringResource(R.string.smas_unavailable),
            fontSize = 13.sp,
            color = Kai.Muted,
            modifier = Modifier.padding(top = 4.dp).testTag("smas_note"),
        )
    }
}

@Composable
private fun PreviewPart(
    title: String,
    empty: String,
    kind: DocKind,
    state: AnalyzerState,
    vm: AnalyzerViewModel,
    onFocus: (DocKind) -> Unit,
) {
    val doc = state.doc(kind)
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        // .preview-part h4: 13px, ПРОПИСНЫЕ, letter-spacing .04em, --muted
        Text(title.uppercase(), fontSize = 13.sp, fontWeight = FontWeight.Bold, letterSpacing = 0.52.sp, color = Kai.Muted)
        when {
            doc.raw.isBlank() -> Text(empty, color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
            state.tapMode -> Column(
                Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 2.dp, vertical = 4.dp),
            ) {
                TapText(doc.tokens, doc.masked, onTap = { onFocus(kind); vm.tapToken(kind, it) }, description = title)
            }
            else -> OutlinedTextField(
                value = doc.edit,
                onValueChange = { v: TextFieldValue -> vm.editPreview(kind, v) },
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min = 120.dp)
                    .onFocusChanged { if (it.isFocused) onFocus(kind) }
                    .testTag("preview_${kind.name}"),
                textStyle = MaterialTheme.typography.bodyMedium.copy(lineHeight = 21.7.sp),
                shape = Kai.ButtonShape,
                minLines = 4,
                maxLines = 16,
                colors = fieldColors(),
            )
        }
    }
}

@Composable
private fun PiiSummary(state: AnalyzerState) {
    val names = mapOf(
        "fio" to stringResource(R.string.pii_fio), "iin" to stringResource(R.string.pii_iin),
        "phone" to stringResource(R.string.pii_phone), "email" to stringResource(R.string.pii_email),
        "case" to stringResource(R.string.pii_case), "addr" to stringResource(R.string.pii_addr),
        "dob" to stringResource(R.string.pii_dob), "doc" to stringResource(R.string.pii_doc),
        "cadastre" to stringResource(R.string.pii_cadastre),
    )
    val total = HashMap<String, Int>()
    listOf(state.app, state.resp).forEach { d -> d.counts.forEach { (k, v) -> total[k] = (total[k] ?: 0) + v } }
    val list = total.filter { it.value > 0 }.map { "${names[it.key] ?: it.key} — ${it.value}" }
    // Как updatePiiBanner() сайта: плашка скрыта, пока ничего не заменено; стиль .note.pii — --warn-bg,
    // рамка --warn-line, текст --warn-fg; <b> заголовок отдельной строкой, затем «Заменено: …».
    if (list.isEmpty()) return
    Note(NoteStyle.WARN, Modifier.testTag("pii_banner")) {
        Text(stringResource(R.string.pii_auto_hidden), color = Kai.WarnFg, fontWeight = FontWeight.Bold, style = MaterialTheme.typography.bodyMedium)
        Text(stringResource(R.string.pii_replaced, list.joinToString(", ")), color = Kai.WarnFg, style = MaterialTheme.typography.bodyMedium)
    }
}

/**
 * «Анализ…» — как #law-progress на сайте: четыре строки этапов, каждая загорается в реальный момент разбора;
 * у текущей — «идёт N с…», у завершённой — «N с».
 */
@Composable
private fun RunningCard(run: RunState.Running, onCancel: () -> Unit) {
    val started = remember { HashMap<Stage, Long>() }
    val finished = remember { HashMap<Stage, Long>() }
    val now = System.currentTimeMillis()
    val steps = listOf(Stage.SANITIZE, Stage.EXTRACT, Stage.QUALIFY, Stage.VERIFY)
    steps.forEach { st ->
        if (run.stage == st) started.getOrPut(st) { now }
        if (run.stage.ordinal > st.ordinal) {
            started.getOrPut(st) { now }
            finished.getOrPut(st) { now }
        }
    }
    var tick by remember { mutableStateOf(0L) }
    LaunchedEffect(run.stage) {
        while (true) {
            tick = System.currentTimeMillis()
            delay(1000)
        }
    }
    KaiCard(Modifier.testTag("law_progress")) {
        Text(stringResource(R.string.progress_title), color = Kai.Fg, style = MaterialTheme.typography.titleMedium)
        StageLine(stringResource(R.string.prog_sanitize), run.stage, Stage.SANITIZE, started, finished, tick)
        StageLine(stringResource(R.string.prog_extract), run.stage, Stage.EXTRACT, started, finished, tick)
        StageLine(stringResource(R.string.prog_qualify), run.stage, Stage.QUALIFY, started, finished, tick)
        StageLine(stringResource(R.string.prog_verify), run.stage, Stage.VERIFY, started, finished, tick)
        if (run.received > 0) {
            Text(stringResource(R.string.received_chars, run.received), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
        }
        GhostButton(stringResource(R.string.btn_cancel), onCancel)
    }
}

@Composable
private fun StageLine(
    text: String,
    current: Stage,
    stage: Stage,
    started: Map<Stage, Long>,
    finished: Map<Stage, Long>,
    tick: Long,
) {
    val done = current.ordinal > stage.ordinal
    val active = current == stage
    val from = started[stage]
    val seconds = when {
        from == null -> null
        done -> (((finished[stage] ?: from) - from) / 1000).toInt()
        else -> ((maxOf(tick, from) - from) / 1000).toInt()
    }
    // .progress li: маркер 18px — кольцо 2px --line; .run — кольцо --accent с прозрачной правой четвертью и
    // вращением (.8 s); .done — заливка --ok с внутренним кольцом 3px цвета карточки; текст 15px: --muted / --fg;
    // .prog-time 13px --muted (на телефоне — строкой ниже, с отступом 30px)
    Row(verticalAlignment = Alignment.Top) {
        Box(Modifier.padding(top = 2.dp)) { StageMarker(active, done) }
        Spacer(Modifier.width(12.dp))
        Column(Modifier.weight(1f)) {
            Text(text, color = if (active || done) Kai.Fg else Kai.Muted, fontSize = 15.sp, lineHeight = 22.5.sp)
            if (seconds != null && (active || done)) {
                Text(
                    stringResource(if (active) R.string.prog_wait else R.string.prog_took, seconds),
                    color = Kai.Muted,
                    fontSize = 13.sp,
                )
            }
        }
    }
}

@Composable
private fun StageMarker(active: Boolean, done: Boolean) {
    val angle = if (active) {
        val t = rememberInfiniteTransition(label = "spin")
        t.animateFloat(0f, 360f, infiniteRepeatable(tween(800, easing = LinearEasing)), label = "spin").value
    } else {
        0f
    }
    Canvas(Modifier.size(18.dp)) {
        val w = 2.dp.toPx()
        val inset = w / 2
        val arcSize = Size(size.width - w, size.height - w)
        when {
            done -> {
                drawCircle(Kai.Ok)
                drawCircle(Kai.Card, radius = size.minDimension / 2 - w, style = Stroke(3.dp.toPx() - w))
            }
            active -> rotate(angle) {
                drawArc(Kai.Accent, startAngle = 0f, sweepAngle = 270f, useCenter = false, topLeft = Offset(inset, inset), size = arcSize, style = Stroke(w))
            }
            else -> drawCircle(Kai.Line, radius = size.minDimension / 2 - inset, style = Stroke(w))
        }
    }
}

@Composable
private fun ErrorCard(run: RunState.Error, onKeyNeeded: (KeyReason, List<String>) -> Unit) {
    Note(NoteStyle.ERROR) {
        val title = when (run.kind) {
            ErrorKind.NO_CREDENTIAL -> stringResource(R.string.err_no_credential)
            ErrorKind.AUTH -> stringResource(R.string.err_auth)
            ErrorKind.SHARED_LIMIT -> stringResource(R.string.limit_text)
            ErrorKind.ALL_MODELS_FAILED -> stringResource(R.string.err_all_models)
            ErrorKind.NETWORK -> stringResource(R.string.err_network)
            ErrorKind.LOCKED -> stringResource(R.string.locked_short)
        }
        Text(title, color = Kai.Err, fontWeight = FontWeight.Bold)
        run.details.forEach {
            Text(it, color = Kai.Fg, fontFamily = FontFamily.Monospace, style = MaterialTheme.typography.bodySmall)
        }
        val reason = when (run.kind) {
            ErrorKind.SHARED_LIMIT -> KeyReason.SHARED_LIMIT
            ErrorKind.AUTH -> KeyReason.KEY_REJECTED
            ErrorKind.NO_CREDENTIAL -> KeyReason.NO_KEY
            else -> null
        }
        if (reason != null) {
            GhostButton(stringResource(R.string.btn_connect_key), { onKeyNeeded(reason, run.details) })
        }
    }
}

@Composable
fun outOfScopeText(area: String?): String = stringResource(outOfScopeRes(area))

/** Как app.py сервера: tr(f"scope_area_{category}") если область из gemini.AREAS, иначе tr("scope_area_other"). */
fun outOfScopeRes(area: String?): Int = when (area) {
    "criminal" -> R.string.oos_criminal
    "labour" -> R.string.oos_labour
    "offences" -> R.string.oos_offences
    "land" -> R.string.oos_land
    "tax" -> R.string.oos_tax
    "civil" -> R.string.oos_civil
    else -> R.string.oos_other
}

@Composable
private fun noticeText(n: Notice): String = when (n.kind) {
    NoticeKind.HIDDEN_SELECTION -> stringResource(R.string.mask_done, n.count)
    NoticeKind.NO_SELECTION -> stringResource(R.string.mask_no_selection)
    NoticeKind.HIDDEN_EVERYWHERE -> stringResource(R.string.mask_everywhere_done, n.count)
    NoticeKind.NOTHING_FOUND -> stringResource(R.string.mask_nothing_found)
    NoticeKind.RESET -> stringResource(R.string.mask_reset)
    NoticeKind.RAW_CHANGED -> stringResource(R.string.mask_raw_changed)
    NoticeKind.SAVED -> stringResource(R.string.saved)
    NoticeKind.COPIED -> stringResource(R.string.copied)
    NoticeKind.EXPORTED -> stringResource(R.string.exported)
    NoticeKind.EXPORT_FAILED -> stringResource(R.string.export_failed)
    NoticeKind.CLIPBOARD_EMPTY -> stringResource(R.string.clipboard_empty)
    NoticeKind.PASTE_TRUNCATED -> stringResource(R.string.paste_truncated, n.count)
    NoticeKind.CLEAN_FAILED -> stringResource(R.string.clean_failed)
}

/**
 * Панель ручной дочистки — как .mask-bar на khalen-k.com: «👆 Скрывать касанием» (переключатель, во всю ширину),
 * «✂️ Скрыть выделенное», «↺ Сбросить правки» и строка «Скрыть фразу везде» с кнопкой «Скрыть везде».
 */
@Composable
private fun MaskToolbar(state: AnalyzerState, vm: AnalyzerViewModel, lastDoc: DocKind) {
    var phrase by rememberSaveable { mutableStateOf("") }
    val bar = stringResource(R.string.mask_bar)
    Column(
        Modifier
            .fillMaxWidth()
            .semantics { contentDescription = bar }
            .testTag("mask_bar"),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        // .mask-bar > .btn.ghost (мин. 44px, 14px; на телефоне «Скрывать касанием» во всю ширину, остальные — по 50%);
        // включённый режим касания — .btn.on: заливка --accent
        val tapText = stringResource(R.string.mode_tap)
        val tapModifier = Modifier
            .fillMaxWidth()
            .testTag("mask_tap")
        if (state.tapMode) {
            Button(
                onClick = { vm.setTapMode(false) },
                modifier = tapModifier.heightIn(min = 44.dp),
                shape = Kai.ButtonShape,
                border = androidx.compose.foundation.BorderStroke(1.dp, Kai.Accent),
                colors = ButtonDefaults.buttonColors(containerColor = Kai.Accent, contentColor = Kai.AccentFg),
                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
            ) { Text(tapText, fontWeight = FontWeight.SemiBold, fontSize = 14.sp) }
        } else {
            GhostButton(tapText, { vm.setTapMode(true) }, tapModifier, compact = true)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            GhostButton(
                stringResource(R.string.btn_hide_selection),
                { vm.hideSelection(lastDoc) },
                Modifier
                    .weight(1f)
                    .testTag("mask_sel"),
                enabled = !state.tapMode,
                compact = true,
            )
            GhostButton(
                stringResource(R.string.btn_reset_edits),
                vm::resetEdits,
                Modifier
                    .weight(1f)
                    .testTag("mask_reset"),
                compact = true,
            )
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            OutlinedTextField(
                value = phrase,
                onValueChange = { phrase = it.take(200) },
                modifier = Modifier
                    .weight(1f)
                    .testTag("mask_phrase"),
                singleLine = true,
                placeholder = { Text(stringResource(R.string.mask_phrase_ph), style = MaterialTheme.typography.bodyMedium) },
                textStyle = MaterialTheme.typography.bodyLarge,
                shape = Kai.ButtonShape,
                colors = fieldColors(),
            )
            // .mask-phrase .btn — обычная кнопка сайта (фон --card), «Скрыть везде»
            GhostButton(
                stringResource(R.string.mask_phrase_btn),
                {
                    vm.hideEverywhere(phrase)
                    phrase = ""
                },
                Modifier.testTag("mask_phrase_btn"),
                enabled = phrase.isNotBlank(),
                filled = true,
                compact = true,
            )
        }
    }
}

/** Обязательное согласие по Закону РК № 94-V: пустое по умолчанию, текст и рамка — как у .consent-strong сайта. */
@Composable
private fun ConsentBox(checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(
        Modifier
            .fillMaxWidth()
            .background(Kai.WarnBg, Kai.NoteShape)
            .border(1.dp, Kai.WarnLine, Kai.NoteShape)
            .clickable { onChange(!checked) }
            .padding(12.dp),
        verticalAlignment = Alignment.Top,
    ) {
        // .consent-strong input: 24×24, accent-color --accent; текст .consent — 14px, line-height 1.45
        Checkbox(
            checked = checked,
            onCheckedChange = onChange,
            modifier = Modifier
                .size(24.dp)
                .testTag("consent"),
            colors = CheckboxDefaults.colors(
                checkedColor = Kai.Accent,
                uncheckedColor = Kai.WarnFg,
                checkmarkColor = Kai.AccentFg,
            ),
        )
        Spacer(Modifier.width(10.dp))
        Text(
            stringResource(R.string.consent_94v),
            color = Kai.WarnFg,
            fontSize = 14.sp,
            lineHeight = 20.3.sp,
        )
    }
}
