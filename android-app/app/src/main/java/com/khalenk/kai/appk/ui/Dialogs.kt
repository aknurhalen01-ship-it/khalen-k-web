package com.khalenk.kai.appk.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.khalenk.kai.appk.R
import com.khalenk.kai.appk.ui.analyzer.fieldColors
import com.khalenk.kai.appk.ui.components.PrimaryButton
import com.khalenk.kai.appk.ui.components.copyToClipboard
import com.khalenk.kai.appk.ui.components.openUrl
import com.khalenk.kai.appk.ui.components.toast
import com.khalenk.kai.appk.ui.theme.Kai

const val AI_STUDIO_KEY_URL = "https://aistudio.google.com/apikey"

/**
 * Окно личного ключа Google AI Studio: вручную из «Профиля», при исчерпании общего бесплатного лимита
 * (429 / 401 / 403 на общем ключе) или если личный ключ не принят Google.
 */
@Composable
fun KeyDialogView(dialog: KeyDialog, vm: MainViewModel) {
    val context = LocalContext.current
    val noBrowser = stringResource(R.string.no_browser)
    var manual by remember { mutableStateOf("") }
    val (title, text) = when (dialog.reason) {
        KeyReason.SHARED_LIMIT -> R.string.limit_title to R.string.limit_text
        KeyReason.KEY_REJECTED -> R.string.key_rejected_title to R.string.key_rejected_text
        KeyReason.NO_KEY -> R.string.key_none_title to R.string.key_none_text
        KeyReason.MANUAL -> R.string.key_dialog_title to R.string.key_dialog_text
    }
    AlertDialog(
        onDismissRequest = vm::closeKeyDialog,
        containerColor = Kai.Card,
        titleContentColor = Kai.Fg,
        textContentColor = Kai.Muted,
        title = { Text(stringResource(title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(stringResource(text), color = Kai.Muted, style = MaterialTheme.typography.bodyMedium)
                dialog.details.forEach {
                    Text(it, fontFamily = FontFamily.Monospace, color = Kai.Err, style = MaterialTheme.typography.bodySmall)
                }
                PrimaryButton(
                    stringResource(R.string.btn_connect_key),
                    onClick = {
                        vm.awaitKeyFromClipboard()
                        openUrl(context, AI_STUDIO_KEY_URL, noBrowser)
                    },
                    modifier = Modifier.fillMaxWidth(),
                )
                Text(stringResource(R.string.key_dialog_steps), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
                when (dialog.error) {
                    KeyError.NOT_FOUND -> Text(stringResource(R.string.key_not_found), color = Kai.WarnFg, style = MaterialTheme.typography.bodySmall)
                    KeyError.INVALID -> Text(stringResource(R.string.key_invalid), color = Kai.Err, style = MaterialTheme.typography.bodySmall)
                    null -> Unit
                }
                OutlinedTextField(
                    value = manual,
                    onValueChange = { manual = it },
                    label = { Text(stringResource(R.string.key_manual)) },
                    singleLine = true,
                    visualTransformation = PasswordVisualTransformation(),
                    colors = fieldColors(),
                    modifier = Modifier.fillMaxWidth(),
                )
                Text(stringResource(R.string.key_storage_note), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
            }
        },
        confirmButton = {
            TextButton(
                onClick = { vm.saveKey(manual) },
                enabled = manual.isNotBlank(),
                colors = ButtonDefaults.textButtonColors(contentColor = Kai.Link, disabledContentColor = Kai.Placeholder),
            ) { Text(stringResource(R.string.btn_save)) }
        },
        dismissButton = { TextButton(onClick = vm::closeKeyDialog) { Text(stringResource(R.string.btn_close), color = Kai.Link) } },
    )
}

/** «Произошёл технический сбой»: текст ошибки прошлого запуска и кнопка «Скопировать текст ошибки». */
@Composable
fun CrashDialog(report: String, onClose: () -> Unit) {
    val context = LocalContext.current
    val copied = stringResource(R.string.copied)
    AlertDialog(
        onDismissRequest = onClose,
        containerColor = Kai.Card,
        titleContentColor = Kai.Fg,
        textContentColor = Kai.Muted,
        title = { Text(stringResource(R.string.crash_title), fontWeight = FontWeight.Bold) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(stringResource(R.string.crash_text), color = Kai.Muted, style = MaterialTheme.typography.bodyMedium)
                PrimaryButton(
                    stringResource(R.string.crash_copy),
                    onClick = { copyToClipboard(context, "K-Ai APPK crash", report); toast(context, copied) },
                    modifier = Modifier.fillMaxWidth(),
                )
                // Весь отчёт с прокруткой: первопричина и цепочка «Caused by» — в начале текста
                Text(
                    report,
                    color = Kai.Fg,
                    fontFamily = FontFamily.Monospace,
                    style = MaterialTheme.typography.bodySmall,
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(max = 220.dp)
                        .verticalScroll(rememberScrollState()),
                )
            }
        },
        confirmButton = { TextButton(onClick = onClose) { Text(stringResource(R.string.btn_close), color = Kai.Link) } },
    )
}

/** «Добровольная поддержка инициативы Khalen K» — дисклеймер дарения. */
@Composable
fun DonateDialog(url: String, onClose: () -> Unit) {
    val context = LocalContext.current
    val noBrowser = stringResource(R.string.no_browser)
    val copied = stringResource(R.string.link_copied)
    AlertDialog(
        onDismissRequest = onClose,
        containerColor = Kai.Card,
        titleContentColor = Kai.Fg,
        textContentColor = Kai.Muted,
        title = { Text(stringResource(R.string.donate_title), fontWeight = FontWeight.Bold) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text(stringResource(R.string.donate_text), style = MaterialTheme.typography.bodyMedium)
                PrimaryButton(stringResource(R.string.donate_open), onClick = { openUrl(context, url, noBrowser) }, modifier = Modifier.fillMaxWidth())
                TextButton(onClick = { copyToClipboard(context, "Khalen K", url); toast(context, copied) }, modifier = Modifier.fillMaxWidth()) {
                    Text(stringResource(R.string.donate_copy), color = Kai.Link)
                }
            }
        },
        confirmButton = { TextButton(onClick = onClose) { Text(stringResource(R.string.btn_close), color = Kai.Link) } },
    )
}
