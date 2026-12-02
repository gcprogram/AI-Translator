package app.aitranslator.ui

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import app.aitranslator.core.Languages
import app.aitranslator.core.OcrLanguages
import app.aitranslator.core.imageIds
import app.aitranslator.io.ExportFormat

/**
 * Texterkennung: gescanntes Dokument (PDF, EPUB, DOCX, JPG/PNG) oder einen Ordner mit Bildern erkennen. Der Text ist korrigierbar
 * und lässt sich speichern (auch ohne Bilder) oder gleich übersetzen.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun OcrScreen(
    state: UiState, vm: MainViewModel, snackbar: SnackbarHostState,
    onBack: () -> Unit, onSettings: () -> Unit, onTranslate: () -> Unit,
) {
    var showFormats by remember { mutableStateOf(false) }
    var pendingFormat by remember { mutableStateOf<ExportFormat?>(null) }
    val installed = remember(state.ocrVersion) { vm.installedOcrLanguages() }
    val fileLauncher = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri -> if (uri != null) vm.recognizeFile(uri) }
    val folderLauncher = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri -> if (uri != null) vm.recognizeFolder(uri) }
    val saveLauncher = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("*/*")) { uri ->
        pendingFormat?.let { format -> if (uri != null) vm.exportOcr(format, uri) }
        pendingFormat = null
    }
    val ocr = state.ocr
    val hasText = ocr.text.isNotBlank()

    Scaffold(
        snackbarHost = { SnackbarHost(snackbar) },
        topBar = {
            TopAppBar(
                title = { Text("Texterkennung (OCR)") },
                navigationIcon = { IconButton(onClick = onBack) { Text("←", style = MaterialTheme.typography.titleLarge) } },
            )
        },
    ) { padding ->
        Column(Modifier.fillMaxSize().padding(padding).padding(horizontal = 12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (installed.isEmpty()) {
                Text("Für die Texterkennung fehlt noch eine Sprachdatei.", color = MaterialTheme.colorScheme.error)
                Button(onClick = onSettings) { Text("Sprachen laden (Einstellungen)") }
            } else {
                val names = OcrLanguages.ordered(state.config.ocrLanguages, installed, state.config.langSource)
                    .mapNotNull { OcrLanguages.byCode(it)?.title }
                Text("Sprachen: ${names.joinToString()}", style = MaterialTheme.typography.bodySmall)
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(
                    onClick = { fileLauncher.launch(arrayOf("application/pdf", "application/epub+zip", "image/jpeg", "image/png",
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document")) },
                    enabled = !state.running && installed.isNotEmpty(), modifier = Modifier.weight(1f),
                ) { Text("Datei…") }
                Button(onClick = { folderLauncher.launch(null) }, enabled = !state.running && installed.isNotEmpty(), modifier = Modifier.weight(1f)) {
                    Text("Bildordner…")
                }
                if (state.running) OutlinedButton(onClick = vm::cancel) { Text("Abbrechen") }
            }
            Text(state.status, style = MaterialTheme.typography.bodySmall)
            LinearProgressIndicator(progress = { state.progress }, modifier = Modifier.fillMaxWidth())
            if (ocr.info.isNotEmpty()) {
                val language = ocr.language?.let { " (${Languages.displayName(it)})" }.orEmpty()
                Text("${ocr.sourceName}$language: ${ocr.info}", style = MaterialTheme.typography.bodySmall)
            }
            if (hasText) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    TextButton(onClick = { showFormats = true }, enabled = !state.running) { Text("Speichern…") }
                    TextButton(onClick = vm::stripOcrImages, enabled = !state.running && imageIds(ocr.text).isNotEmpty()) { Text("Bilder entfernen") }
                    TextButton(onClick = onTranslate, enabled = !state.running) { Text("Übersetzen") }
                }
            }
            OutlinedTextField(
                value = ocr.text, onValueChange = vm::editOcrText, enabled = !state.running,
                label = { Text("Erkannter Text (korrigierbar)") },
                modifier = Modifier.fillMaxWidth().weight(1f),
            )
        }
    }

    if (showFormats) {
        FormatDialog(onDismiss = { showFormats = false }) { format ->
            showFormats = false
            pendingFormat = format
            saveLauncher.launch(vm.suggestedOcrFileName(format))
        }
    }
}
