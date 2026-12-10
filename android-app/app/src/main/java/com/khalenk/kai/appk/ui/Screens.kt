package com.khalenk.kai.appk.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.width
import com.khalenk.kai.appk.auth.KeySource
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Lock
import androidx.compose.material.icons.outlined.Shield
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.khalenk.kai.appk.BuildConfig
import com.khalenk.kai.appk.R
import com.khalenk.kai.appk.update.UpdateCheckResult
import com.khalenk.kai.appk.update.UpdateConfig
import com.khalenk.kai.appk.update.UpdateDownloadState
import com.khalenk.kai.appk.update.UpdateFailure
import com.khalenk.kai.appk.update.UpdateInfo
import com.khalenk.kai.appk.ui.components.GhostButton
import com.khalenk.kai.appk.ui.components.KaiCard
import com.khalenk.kai.appk.ui.components.Note
import com.khalenk.kai.appk.ui.components.NoteStyle
import com.khalenk.kai.appk.ui.components.PrimaryButton
import com.khalenk.kai.appk.ui.components.openUrl
import com.khalenk.kai.appk.ui.theme.Kai

/**
 * «Условия использования и конфиденциальность». Цвета заданы явно на каждом тексте: заголовки #F1F5F9,
 * абзацы #CBD5E1 на карточке #161F30 — на телефоне в v1.0.2 здесь был чёрный текст на тёмном фоне.
 */
@Composable
fun TermsScreen(accepted: Boolean, onAccept: () -> Unit, onBack: () -> Unit) {
    Column(
        Modifier
            .fillMaxSize()
            .background(Kai.Bg)
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Outlined.Shield, contentDescription = null, tint = Kai.Accent, modifier = Modifier.size(32.dp))
            Spacer(Modifier.width(10.dp))
            Text("K-Ai APPK", color = Kai.Fg, style = MaterialTheme.typography.titleLarge)
        }
        Text(stringResource(R.string.app_subtitle), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
        Text(stringResource(R.string.terms_title), color = Kai.Fg, style = MaterialTheme.typography.headlineSmall)
        KaiCard { Text(stringResource(R.string.terms_body), color = Kai.Muted, style = MaterialTheme.typography.bodyMedium) }
        Text(stringResource(R.string.privacy_title), color = Kai.Fg, style = MaterialTheme.typography.titleLarge)
        KaiCard { Text(stringResource(R.string.privacy_body), color = Kai.Muted, style = MaterialTheme.typography.bodyMedium) }
        if (accepted) {
            GhostButton(stringResource(R.string.btn_back), onBack, Modifier.fillMaxWidth())
        } else {
            PrimaryButton(stringResource(R.string.btn_accept_terms), onAccept, Modifier.fillMaxWidth())
        }
    }
}

/** Экран остановки: только при явном "serviceStatus": "stopped" от khalen-k.com. */
@Composable
fun LockedScreen(onCheck: () -> Unit, update: UpdateInfo?, onUpdate: (UpdateInfo) -> Unit) {
    val context = LocalContext.current
    val noBrowser = stringResource(R.string.no_browser)
    Box(
        Modifier
            .fillMaxSize()
            .background(Kai.Bg)
            .padding(24.dp),
        contentAlignment = Alignment.Center,
    ) {
        Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(14.dp)) {
            Icon(Icons.Outlined.Lock, null, tint = Kai.Err, modifier = Modifier.size(48.dp))
            Text(stringResource(R.string.locked_title), style = MaterialTheme.typography.titleLarge, textAlign = TextAlign.Center)
            Text(stringResource(R.string.locked_text), color = Kai.Muted, textAlign = TextAlign.Center)
            update?.let { PrimaryButton(stringResource(R.string.btn_update_now, it.versionName), { onUpdate(it) }, Modifier.fillMaxWidth()) }
            GhostButton(stringResource(R.string.btn_check_again), onCheck, Modifier.fillMaxWidth())
            GhostButton(stringResource(R.string.btn_download_page), { openUrl(context, UpdateConfig.DOWNLOAD_PAGE, noBrowser) }, Modifier.fillMaxWidth())
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ProfileScreen(
    session: SessionState,
    update: UpdateInfo?,
    download: UpdateDownloadState,
    onRemoveKey: () -> Unit,
    onConnectKey: () -> Unit,
    onLang: (String) -> Unit,
    onCheckUpdates: () -> Unit,
    onUpdate: (UpdateInfo) -> Unit,
    onInstall: (java.io.File) -> Unit,
    onTerms: () -> Unit,
    onDonate: (() -> Unit)?,
) {
    Column(
        Modifier
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Text(stringResource(R.string.profile_title), color = Kai.Fg, style = MaterialTheme.typography.headlineSmall)
        KaiCard {
            Text(stringResource(R.string.key_section_title), color = Kai.Fg, style = MaterialTheme.typography.titleMedium)
            val (status, color) = when (session.keySource) {
                KeySource.PERSONAL -> stringResource(R.string.key_status_personal) to Kai.Ok
                KeySource.SHARED -> stringResource(R.string.key_status_shared) to Kai.Muted
                KeySource.NONE -> stringResource(R.string.key_status_none) to Kai.WarnFg
            }
            Text(status, color = color, style = MaterialTheme.typography.bodyMedium)
            Text(stringResource(R.string.key_section_hint), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
            if (session.keySource == KeySource.PERSONAL) {
                GhostButton(stringResource(R.string.btn_remove_key), onRemoveKey, danger = true)
            } else {
                GhostButton(stringResource(R.string.btn_connect_key), onConnectKey)
            }
        }
        KaiCard {
            Text(stringResource(R.string.lang_title), style = MaterialTheme.typography.titleMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                listOf("kk" to "ҚАЗ", "ru" to "РУС", "en" to "ENG").forEach { (code, label) ->
                    FilterChip(
                        selected = session.lang == code,
                        onClick = { onLang(code) },
                        label = { Text(label) },
                        shape = Kai.ChipShape,
                        colors = FilterChipDefaults.filterChipColors(
                            containerColor = Kai.Card, labelColor = Kai.Fg,
                            selectedContainerColor = Kai.AccentButton, selectedLabelColor = Kai.AccentFg,
                        ),
                    )
                }
            }
            Text(stringResource(R.string.lang_hint), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
        }
        KaiCard {
            Text(stringResource(R.string.updates_title), style = MaterialTheme.typography.titleMedium)
            Text(stringResource(R.string.version_line, BuildConfig.VERSION_NAME, BuildConfig.APPLICATION_ID), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
            update?.let { info ->
                Note(NoteStyle.INFO) {
                    Text(stringResource(R.string.update_available, info.versionName), color = Kai.InfoFg, fontWeight = FontWeight.Bold)
                    if (info.changelog.isNotEmpty()) Text(info.changelog, color = Kai.InfoFg, style = MaterialTheme.typography.bodySmall)
                }
            }
            when (download) {
                is UpdateDownloadState.Downloading -> {
                    val p = download.percent
                    if (p != null) {
                        LinearProgressIndicator(progress = { p / 100f }, modifier = Modifier.fillMaxWidth(), color = Kai.Accent, trackColor = Kai.Line)
                    } else {
                        LinearProgressIndicator(modifier = Modifier.fillMaxWidth(), color = Kai.Accent, trackColor = Kai.Line)
                    }
                }
                is UpdateDownloadState.Ready -> PrimaryButton(stringResource(R.string.btn_install), { onInstall(download.file) }, Modifier.fillMaxWidth())
                is UpdateDownloadState.Failed -> Text(updateFailureText(download.failure), color = Kai.Err, style = MaterialTheme.typography.bodySmall)
                UpdateDownloadState.Idle -> update?.let { PrimaryButton(stringResource(R.string.btn_update_now, it.versionName), { onUpdate(it) }, Modifier.fillMaxWidth()) }
            }
            GhostButton(stringResource(R.string.btn_check_updates), onCheckUpdates)
            when (session.updateCheck) {
                UpdateCheckResult.UpToDate -> Text(stringResource(R.string.up_to_date), color = Kai.Ok, style = MaterialTheme.typography.bodySmall)
                UpdateCheckResult.Failed, UpdateCheckResult.Skipped ->
                    Text(stringResource(R.string.update_check_failed), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
                else -> Unit
            }
        }
        KaiCard {
            Text(stringResource(R.string.about_title), style = MaterialTheme.typography.titleMedium)
            Text(stringResource(R.string.about_text), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                GhostButton(stringResource(R.string.terms_title), onTerms)
                onDonate?.let { GhostButton("♥ " + stringResource(R.string.donate_chip), it) }
            }
        }
    }
}

@Composable
private fun updateFailureText(f: UpdateFailure): String = when (f) {
    UpdateFailure.NETWORK -> stringResource(R.string.upd_fail_network)
    UpdateFailure.UNTRUSTED_LINK -> stringResource(R.string.upd_fail_link)
    UpdateFailure.TOO_LARGE -> stringResource(R.string.upd_fail_size)
    UpdateFailure.INTEGRITY -> stringResource(R.string.upd_fail_sha)
    UpdateFailure.NOT_KAI -> stringResource(R.string.upd_fail_package)
    UpdateFailure.WRONG_CERT -> stringResource(R.string.upd_fail_cert)
    UpdateFailure.STORAGE -> stringResource(R.string.upd_fail_storage)
}
