package com.khalenk.kai.appk.ui.archive

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import com.khalenk.kai.appk.R
import com.khalenk.kai.appk.ai.ReportRenderer
import com.khalenk.kai.appk.data.AnalysisEntity
import com.khalenk.kai.appk.data.KaiDatabase
import com.khalenk.kai.appk.ui.analyzer.ExportActions
import com.khalenk.kai.appk.ui.components.GhostButton
import com.khalenk.kai.appk.ui.components.KaiCard
import com.khalenk.kai.appk.ui.theme.Kai
import java.text.DateFormat
import java.util.Date

@Composable
fun ArchiveScreen(vm: ArchiveViewModel) {
    val items by vm.items.collectAsState()
    val opened by vm.opened.collectAsState()
    var confirmClear by remember { mutableStateOf(false) }
    var confirmDelete by remember { mutableStateOf<Long?>(null) }

    val current = opened
    if (current != null) {
        Column(
            Modifier
                .verticalScroll(rememberScrollState())
                .padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            GhostButton(stringResource(R.string.btn_back), vm::close)
            Text(title(current), style = MaterialTheme.typography.titleLarge)
            Text(DateFormat.getDateTimeInstance().format(Date(current.createdAt)), color = Kai.Muted, style = MaterialTheme.typography.bodySmall)
            KaiCard { SelectionContainer { Text(current.resultText, style = MaterialTheme.typography.bodyMedium) } }
            ExportActions(text = current.resultText, markdown = current.resultMarkdown, draft = current.draft)
            GhostButton(stringResource(R.string.btn_delete_record), { confirmDelete = current.id }, Modifier.fillMaxWidth(), danger = true)
        }
    } else {
        LazyColumn(contentPadding = PaddingValues(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            item {
                Text(stringResource(R.string.archive_title), style = MaterialTheme.typography.headlineSmall)
                Text(
                    stringResource(R.string.archive_hint, KaiDatabase.MAX_RECORDS),
                    color = Kai.Muted,
                    style = MaterialTheme.typography.bodySmall,
                    modifier = Modifier.padding(top = 4.dp),
                )
            }
            if (items.isEmpty()) {
                item { Text(stringResource(R.string.archive_empty), color = Kai.Muted) }
            }
            items(items, key = { it.id }) { e ->
                Column(
                    Modifier
                        .fillMaxWidth()
                        .background(Kai.Card, Kai.CardShape)
                        .border(1.dp, Kai.Line, Kai.CardShape)
                        .clickable { vm.open(e) }
                        .padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Text(title(e), style = MaterialTheme.typography.titleSmall)
                    Text(
                        DateFormat.getDateTimeInstance().format(Date(e.createdAt)) + " · " + ReportRenderer.heading(e.lang, e.target),
                        color = Kai.Muted,
                        style = MaterialTheme.typography.bodySmall,
                    )
                    TextButton(onClick = { confirmDelete = e.id }) { Text(stringResource(R.string.btn_delete_record), color = Kai.Err) }
                }
            }
            if (items.isNotEmpty()) {
                item { GhostButton(stringResource(R.string.btn_clear_archive), { confirmClear = true }, Modifier.fillMaxWidth(), danger = true) }
            }
        }
    }

    if (confirmClear) {
        AlertDialog(
            onDismissRequest = { confirmClear = false },
            containerColor = Kai.Card,
            titleContentColor = Kai.Fg,
            textContentColor = Kai.Muted,
            title = { Text(stringResource(R.string.btn_clear_archive)) },
            text = { Text(stringResource(R.string.clear_archive_confirm)) },
            confirmButton = { TextButton(onClick = { vm.clearAll(); confirmClear = false }) { Text(stringResource(R.string.btn_delete), color = Kai.Err) } },
            dismissButton = { TextButton(onClick = { confirmClear = false }) { Text(stringResource(R.string.btn_close), color = Kai.Link) } },
        )
    }
    confirmDelete?.let { id ->
        AlertDialog(
            onDismissRequest = { confirmDelete = null },
            containerColor = Kai.Card,
            titleContentColor = Kai.Fg,
            textContentColor = Kai.Muted,
            title = { Text(stringResource(R.string.btn_delete_record)) },
            text = { Text(stringResource(R.string.delete_record_confirm)) },
            confirmButton = { TextButton(onClick = { vm.delete(id); confirmDelete = null }) { Text(stringResource(R.string.btn_delete), color = Kai.Err) } },
            dismissButton = { TextButton(onClick = { confirmDelete = null }) { Text(stringResource(R.string.btn_close), color = Kai.Link) } },
        )
    }
}

@Composable
private fun title(e: AnalysisEntity): String = e.authority.ifBlank { stringResource(R.string.archive_no_authority) }
