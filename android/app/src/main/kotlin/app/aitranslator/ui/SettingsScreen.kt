package app.aitranslator.ui

import androidx.compose.material3.Checkbox
import app.aitranslator.core.OcrLanguages
import android.content.Intent
import android.net.Uri
import android.os.PowerManager
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.MenuAnchorType
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.RadioButton
import androidx.compose.material3.TextButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import app.aitranslator.core.ADDRESS_AUTO
import app.aitranslator.core.ADDRESS_DU
import app.aitranslator.core.ADDRESS_SIE
import app.aitranslator.core.BACKEND_DEVICE
import app.aitranslator.core.BACKEND_LMSTUDIO
import app.aitranslator.core.MAX_CHUNK_CHARS
import app.aitranslator.core.MIN_CHUNK_CHARS
import app.aitranslator.core.ModelCatalog
import app.aitranslator.core.OwnCa
import java.io.File
import app.aitranslator.ondevice.OnDeviceBackend

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(state: UiState, vm: MainViewModel, snackbar: SnackbarHostState, onBack: () -> Unit) {
    val config = state.config
    var serverUrl by remember { mutableStateOf(config.serverUrl) }
    var apiKey by remember { mutableStateOf(config.apiKey) }
    var caPem by remember { mutableStateOf(config.caPem) }
    var model by remember { mutableStateOf(config.model) }
    var chunk by remember { mutableStateOf(config.maxChunkChars.toString()) }
    var stream by remember { mutableStateOf(config.stream) }
    var useContext by remember { mutableStateOf(config.useContext) }
    var checkPronouns by remember { mutableStateOf(config.checkPronouns) }
    var address by remember { mutableStateOf(config.address) }
    var detectLanguage by remember { mutableStateOf(config.detectLanguage) }
    var ocrMixed by remember { mutableStateOf(config.ocrMixed) }
    var ocrKeepImages by remember { mutableStateOf(config.ocrKeepImages) }
    var prompt by remember { mutableStateOf(config.translationPrompt) }
    var modelMenu by remember { mutableStateOf(false) }
    var backend by remember { mutableStateOf(config.backend) }
    var deviceUri by remember { mutableStateOf(config.deviceModelUri) }
    var deviceName by remember { mutableStateOf(config.deviceModelName) }
    val context = LocalContext.current
    val caPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            val text = runCatching {
                context.contentResolver.openInputStream(uri)?.use { it.readNBytes(64 * 1024).toString(Charsets.UTF_8) }
            }.getOrNull().orEmpty()
            if (OwnCa.parse(text).isEmpty()) vm.showMessage("Das ist kein Zertifikat. Gebraucht wird llm-ca.crt vom Server (./llm.sh cert).")
            else caPem = text.trim()
        }
    }
    val modelPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            // Dauerhaften Lesezugriff merken: die Datei wird nicht kopiert, sondern bei jedem Start direkt gelesen
            runCatching { context.contentResolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION) }
            deviceUri = uri.toString()
            deviceName = OnDeviceBackend.displayName(context, uri)
        }
    }

    // "Modelle laden" wählt bei leerem Feld das erste Modell; die lokale Eingabe muss das übernehmen
    LaunchedEffect(config.model) { if (model.isBlank()) model = config.model }
    // Ein fertiger Download wählt das Modell selbst (und schaltet auf „Modell auf dem Gerät“)
    LaunchedEffect(config.deviceModelUri, config.backend) {
        if (config.backend == BACKEND_DEVICE && config.deviceModelUri != deviceUri) {
            backend = config.backend
            deviceUri = config.deviceModelUri
            deviceName = config.deviceModelName
        }
    }

    fun save() {
        val chars = chunk.toIntOrNull()
        if (chars == null) {
            vm.showMessage("Teilstücklänge muss eine ganze Zahl sein.")
            return
        }
        if (backend == BACKEND_DEVICE && deviceUri.isBlank()) {
            vm.showMessage("Bitte eine Modelldatei (.gguf) wählen.")
            return
        }
        vm.saveConfig(
            vm.state.value.config.copy(
                backend = backend, deviceModelUri = deviceUri, deviceModelName = deviceName,
                serverUrl = serverUrl, apiKey = apiKey, caPem = caPem.trim(), model = model.trim(), maxChunkChars = chars,
                stream = stream, useContext = useContext, checkPronouns = checkPronouns, address = address, detectLanguage = detectLanguage, translationPrompt = prompt,
                ocrMixed = ocrMixed, ocrKeepImages = ocrKeepImages,
            ),
        )
        onBack()
    }

    Scaffold(
        snackbarHost = { SnackbarHost(snackbar) },
        topBar = {
            TopAppBar(
                title = { Text("Einstellungen") },
                navigationIcon = { IconButton(onClick = onBack) { Text("←", style = MaterialTheme.typography.titleLarge) } },
            )
        },
    ) { padding ->
        Column(
            Modifier.fillMaxSize().padding(padding).padding(horizontal = 16.dp).verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Text("Wo soll übersetzt werden?", style = MaterialTheme.typography.labelLarge)
            BackendChoice("LM Studio im Netzwerk (schnell, braucht den PC)", backend == BACKEND_LMSTUDIO) { backend = BACKEND_LMSTUDIO }
            BackendChoice("Modell auf dem Gerät (offline, langsamer)", backend == BACKEND_DEVICE) { backend = BACKEND_DEVICE }
            if (backend == BACKEND_LMSTUDIO) {
            OutlinedTextField(
                serverUrl, { serverUrl = it }, label = { Text("Adresse des Servers (URL)") }, singleLine = true, modifier = Modifier.fillMaxWidth(),
                supportingText = { Text("z. B. http://192.168.0.10:1234 – Port und /v1 sind egal") },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
            )
            OutlinedTextField(
                apiKey, { apiKey = it }, label = { Text("API-Schlüssel (LM Studio: Developer-Einstellungen)") }, singleLine = true,
                visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth(),
            )
            // Eigener https-Server (llm-server): seine Zertifizierungsstelle, nur für diese App; Fingerabdruck zum Vergleichen mit ./llm.sh cert
            val caInfo = OwnCa.describe(caPem)
            Text(
                if (caInfo == null) "CA-Zertifikat: keins (Zertifikate des Systems). Für einen eigenen https-Server llm-ca.crt wählen."
                else "CA-Zertifikat:\n$caInfo",
                style = MaterialTheme.typography.bodySmall,
            )
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = { caPicker.launch(arrayOf("*/*")) }) { Text("CA-Datei wählen…") }
                if (caInfo != null) OutlinedButton(onClick = { caPem = "" }) { Text("Entfernen") }
            }
            // Reine Auswahl mit Pfeil im Feld (keine Tastatur); die Liste kommt über "Modelle laden"
            ExposedDropdownMenuBox(
                expanded = modelMenu,
                onExpandedChange = { if (config.models.isNotEmpty()) modelMenu = it },
            ) {
                OutlinedTextField(
                    value = model, onValueChange = { model = it }, label = { Text("Modell") }, singleLine = true,
                    readOnly = true,
                    trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(expanded = modelMenu) },
                    supportingText = if (config.models.isEmpty()) ({ Text("Erst „Modelle laden“ antippen") }) else null,
                    modifier = Modifier.menuAnchor(MenuAnchorType.PrimaryNotEditable).fillMaxWidth(),
                )
                ExposedDropdownMenu(expanded = modelMenu, onDismissRequest = { modelMenu = false }) {
                    config.models.forEach { name ->
                        DropdownMenuItem(
                            text = { Text(name) }, onClick = { model = name; modelMenu = false },
                            contentPadding = ExposedDropdownMenuDefaults.ItemContentPadding,
                        )
                    }
                }
            }
            OutlinedButton(onClick = { vm.loadModels(serverUrl, apiKey, caPem) }, enabled = !state.modelsLoading) {
                Text(if (state.modelsLoading) "Lade…" else "Modelle laden")
            }
            } else {
                Text(
                    "Das Modell läuft komplett auf dem Handy, ohne PC und ohne Internet. Es braucht rund 3 GB freien Arbeitsspeicher, " +
                        "und die Übersetzung dauert deutlich länger als am PC. Schließe vorher andere Apps.",
                    style = MaterialTheme.typography.bodySmall,
                )
                DeviceModels(state, vm, deviceUri) { file -> deviceUri = Uri.fromFile(file).toString(); deviceName = file.name }
                Text("Oder eine eigene Datei:", style = MaterialTheme.typography.labelLarge)
                OutlinedButton(onClick = { modelPicker.launch(arrayOf("*/*")) }) { Text("Modelldatei wählen…") }
                Text(
                    if (deviceName.isBlank()) "Noch keine Datei gewählt." else "Gewählt: $deviceName",
                    style = MaterialTheme.typography.bodyMedium,
                )
                if (deviceName.isNotBlank() && "translategemma" !in deviceName.lowercase()) {
                    Text(
                        "Der Name enthält nicht „translategemma“: auf dem Gerät werden nur TranslateGemma-Modelle unterstützt.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error,
                    )
                }
            }
            OutlinedTextField(
                chunk, { chunk = it }, label = { Text("Teilstücklänge in Zeichen ($MIN_CHUNK_CHARS–$MAX_CHUNK_CHARS)") }, singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), modifier = Modifier.fillMaxWidth(),
            )
            SwitchRow("Übersetzung beim Entstehen anzeigen", stream) { stream = it }
            SwitchRow("Vorgängerabschnitt als Kontext mitsenden", useContext) { useContext = it }
            SwitchRow("Englisch → Deutsch: „she“ nie als „er“ (Hinweis, sonst Ersetzung)", checkPronouns) { checkPronouns = it }
            AddressRow(address) { address = it }
            SwitchRow("Originalsprache aus dem Dokument erkennen (überstimmt die Auswahl)", detectLanguage) { detectLanguage = it }
            BatteryOptimizationRow()
            OcrSettings(state, vm)
            SwitchRow("Gemischte PDFs Seite für Seite prüfen (sonst gilt: ganzes Dokument Text oder Bild)", ocrMixed) { ocrMixed = it }
            SwitchRow("Abbildungen aus Scans übernehmen (höchstens 100 dpi)", ocrKeepImages) { ocrKeepImages = it }
            OutlinedTextField(
                prompt, { prompt = it }, label = { Text("Prompt (nicht TranslateGemma)") }, minLines = 3, maxLines = 6,
                modifier = Modifier.fillMaxWidth(),
            )
            Button(onClick = ::save, modifier = Modifier.fillMaxWidth()) { Text("Speichern") }
        }
    }
}

/** Modelle zum Herunterladen (Katalog) und die schon vorhandenen Dateien im Modellordner der App, eine davon wählbar. */
@Composable
private fun DeviceModels(state: UiState, vm: MainViewModel, selectedUri: String, onChoose: (File) -> Unit) {
    val files = remember(state.modelsVersion) { vm.localModels() }
    Text("Modelle zum Herunterladen", style = MaterialTheme.typography.labelLarge)
    ModelCatalog.forPhone.forEach { entry ->
        val file = File(vm.modelsDir(), entry.filename)
        val have = file.exists() && state.download?.id != entry.id
        val partial = remember(state.modelsVersion, state.download) { vm.hasPartialDownload(entry) }
        val downloading = state.download?.takeIf { it.id == entry.id }
        Card(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("${entry.title} (%.1f GB)".format(entry.bytes / 1e9), style = MaterialTheme.typography.titleSmall)
                Text(entry.note, style = MaterialTheme.typography.bodySmall)
                if (downloading != null) {
                    LinearProgressIndicator(progress = { if (downloading.total > 0) downloading.done.toFloat() / downloading.total else 0f }, modifier = Modifier.fillMaxWidth())
                    Text("%.0f von %.0f MB".format(downloading.done / 1e6, downloading.total / 1e6), style = MaterialTheme.typography.bodySmall)
                    OutlinedButton(onClick = vm::cancelDownload) { Text("Abbrechen") }
                } else if (have) {
                    Text(if (selectedUri == Uri.fromFile(file).toString()) "Geladen und gewählt" else "Geladen", style = MaterialTheme.typography.bodySmall)
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedButton(onClick = { onChoose(file) }) { Text("Wählen") }
                        TextButton(onClick = { vm.deleteModel(file) }) { Text("Löschen") }
                    }
                } else {
                    Button(onClick = { vm.downloadModel(entry) }, enabled = state.download == null && !state.running) { Text(if (partial) "Fortsetzen" else "Laden") }
                }
            }
        }
    }
    val others = files.filter { f -> ModelCatalog.forPhone.none { it.filename == f.name } }
    if (others.isNotEmpty()) {
        Text("Weitere Dateien im Modellordner", style = MaterialTheme.typography.labelLarge)
        others.forEach { file ->
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                RadioButton(selected = selectedUri == Uri.fromFile(file).toString(), onClick = { onChoose(file) })
                Text(file.name, Modifier.weight(1f))
                TextButton(onClick = { vm.deleteModel(file) }) { Text("Löschen") }
            }
        }
    }
}

/** Sprachdateien der Texterkennung: wählen, laden, löschen. Die Auswahl gilt sofort. */
@Composable
private fun OcrSettings(state: UiState, vm: MainViewModel) {
    val installed = remember(state.ocrVersion) { vm.installedOcrLanguages() }
    val downloading = state.download?.takeIf { it.id == "ocr" }
    Text("Texterkennung (OCR) für gescannte Dokumente", style = MaterialTheme.typography.labelLarge)
    Text(
        "Sprachen der Vorlagen wählen; die passende wird an der ersten Seite erkannt. Jede Sprache ist eine Datei von 4–15 MB.",
        style = MaterialTheme.typography.bodySmall,
    )
    OcrLanguages.ALL.forEach { lang ->
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Checkbox(checked = lang.code in state.config.ocrLanguages, onCheckedChange = { vm.setOcrLanguage(lang.code, it) })
            Text(lang.title, Modifier.weight(1f))
            if (lang.code in installed) {
                Text("geladen", style = MaterialTheme.typography.bodySmall)
                TextButton(onClick = { vm.deleteOcrLanguage(lang.code) }, enabled = downloading == null) { Text("Löschen") }
            } else {
                Text("fehlt, ${lang.sizeText}", style = MaterialTheme.typography.bodySmall)
            }
        }
    }
    if (downloading != null) {
        Text(downloading.title, style = MaterialTheme.typography.bodySmall)
        LinearProgressIndicator(progress = { if (downloading.total > 0) downloading.done.toFloat() / downloading.total else 0f }, modifier = Modifier.fillMaxWidth())
        OutlinedButton(onClick = vm::cancelDownload) { Text("Abbrechen") }
    } else {
        // auch nur fehlende Wörterlisten (Prüfschritt): früher blieb der Knopf dann grau
        val missing = state.config.ocrLanguages.any { it !in installed } || remember(state.ocrVersion, state.config.ocrLanguages) { vm.ocrWordListsMissing() }
        OutlinedButton(onClick = vm::downloadOcrLanguages, enabled = missing && state.download == null && !state.running) {
            Text("Fehlende Sprachen laden")
        }
    }
}

/**
 * Der Vordergrunddienst hält eine laufende Übersetzung bei gesperrtem Bildschirm am Leben. Manche Handys schränken Apps im
 * Ruhezustand trotzdem ein; dann hilft es, die Akku-Optimierung für diese App auszuschalten.
 */
@Composable
private fun BatteryOptimizationRow() {
    val context = LocalContext.current
    var refresh by remember { mutableIntStateOf(0) }
    val ignoring = remember(refresh) {
        context.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(context.packageName)
    }
    val launcher = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { refresh++ }
    Text(
        "Bricht die Übersetzung bei gesperrtem Handy trotzdem ab, hilft es, die Akku-Optimierung für diese App auszuschalten.",
        style = MaterialTheme.typography.bodySmall,
    )
    OutlinedButton(
        onClick = {
            launcher.launch(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:${context.packageName}")))
        },
        enabled = !ignoring,
    ) { Text(if (ignoring) "Akku-Optimierung ist aus" else "Akku-Optimierung ausschalten") }
}

@Composable
private fun BackendChoice(label: String, selected: Boolean, onSelect: () -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        RadioButton(selected = selected, onClick = onSelect)
        TextButton(onClick = onSelect) { Text(label) }
    }
}

/** Anrede im Deutschen: automatisch (Modell entscheidet), du oder Sie. */
@Composable
private fun AddressRow(address: String, onChange: (String) -> Unit) {
    Column(Modifier.fillMaxWidth()) {
        Text("Anrede im Deutschen („you“)")
        Row(verticalAlignment = Alignment.CenterVertically) {
            for ((value, label) in listOf(ADDRESS_AUTO to "automatisch", ADDRESS_DU to "du", ADDRESS_SIE to "Sie")) {
                RadioButton(address == value, { onChange(value) })
                Text(label, modifier = Modifier.padding(end = 12.dp))
            }
        }
    }
}

@Composable
private fun SwitchRow(label: String, checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
        Text(label, modifier = Modifier.weight(1f))
        Switch(checked, onChange)
    }
}
