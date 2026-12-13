package app.aitranslator.ui

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import app.aitranslator.core.Languages
import app.aitranslator.io.ExportFormat

/**
 * Stapelübersetzung: mehrere Dateien oder einen ganzen Ordner nacheinander übersetzen und speichern, ohne Eingriff je Datei.
 * Sprachen, Modell, Glossar und Schalter gelten wie eingestellt; die KI-Vorschläge zum Glossar entfallen (keine Rückfrage).
 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun BatchScreen(state: UiState, vm: MainViewModel, snackbar: SnackbarHostState, onBack: () -> Unit) {
    val b = state.batch
    val pickFolder = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri -> uri?.let(vm::chooseBatchFolder) }
    val pickFiles = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris -> vm.chooseBatchFiles(uris) }
    val pickTarget = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri -> uri?.let(vm::chooseBatchTarget) }
    Scaffold(
        snackbarHost = { SnackbarHost(snackbar) },
        topBar = {
            TopAppBar(
                title = { Text("Stapel übersetzen") },
                navigationIcon = { IconButton(onClick = onBack) { Text("←", style = MaterialTheme.typography.titleLarge) } },
            )
        },
    ) { padding ->
        Column(
            Modifier.fillMaxSize().padding(padding).padding(horizontal = 12.dp).verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(
                "Übersetzt alle Dokumente (TXT, MD, DOCX, PDF, EPUB, HTML) nacheinander und speichert jedes als „Name (Sprache)“. " +
                    "Dokumente ohne Text (Scans) oder schon in der Zielsprache werden übersprungen. Glossar: das gewählte, ohne KI-Vorschläge.",
                style = MaterialTheme.typography.bodySmall,
            )
            Text(
                "Sprachen: ${Languages.displayName(state.config.langSource)} → ${Languages.displayName(state.config.langTarget)}" +
                    if (state.config.detectLanguage) " (Original wird je Datei erkannt)" else "",
                style = MaterialTheme.typography.bodySmall,
            )
            Text(
                when {
                    b.folder != null -> "Ordner „${b.folderName}“"
                    b.files.isNotEmpty() -> "${b.files.size} Datei(en)"
                    else -> "Noch nichts gewählt."
                },
                style = MaterialTheme.typography.bodyMedium,
            )
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                OutlinedButton(onClick = { pickFolder.launch(null) }, enabled = !state.running) { Text("Ordner…") }
                OutlinedButton(onClick = { pickFiles.launch(arrayOf("*/*")) }, enabled = !state.running) { Text("Dateien…") }
                OutlinedButton(onClick = { pickTarget.launch(null) }, enabled = !state.running) { Text("Zielordner…") }
                if (b.target != null) TextButton(onClick = { vm.chooseBatchTarget(null) }, enabled = !state.running) { Text("Standardziel") }
            }
            vm.batchTargetText().takeIf { it.isNotEmpty() }?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
            Text("Format", style = MaterialTheme.typography.labelMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                ExportFormat.entries.forEach { format ->
                    FilterChip(selected = b.format == format, onClick = { vm.changeBatch(format = format) }, label = { Text(format.label) }, enabled = !state.running)
                }
            }
            if (b.folder != null) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Switch(checked = b.recursive, onCheckedChange = { vm.changeBatch(recursive = it) }, enabled = !state.running)
                    Text("Unterordner einbeziehen (Aufbau wird gespiegelt)", style = MaterialTheme.typography.bodySmall)
                }
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Switch(checked = b.overwrite, onCheckedChange = { vm.changeBatch(overwrite = it) }, enabled = !state.running)
                Text("Vorhandene Übersetzungen überschreiben", style = MaterialTheme.typography.bodySmall)
            }
            if (state.running) {
                Button(onClick = vm::cancel) { Text("Abbrechen") }
                Text(state.status, style = MaterialTheme.typography.bodySmall)
                LinearProgressIndicator(progress = { state.progress }, modifier = Modifier.fillMaxWidth())
            } else {
                Button(onClick = vm::startBatch, enabled = b.folder != null || b.files.isNotEmpty()) { Text("Alle übersetzen") }
            }
            if (b.report.isNotEmpty()) {
                Card(Modifier.fillMaxWidth()) {
                    SelectionContainer { Text(b.report, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(12.dp)) }
                }
            }
        }
    }
}
