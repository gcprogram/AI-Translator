package app.aitranslator.ui

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.material3.Card
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.AlertDialog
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
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.OffsetMapping
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.input.TransformedText
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import app.aitranslator.core.Languages
import app.aitranslator.core.OcrLanguages
import app.aitranslator.core.OcrProblem
import app.aitranslator.core.imageIds
import app.aitranslator.io.ExportFormat
import kotlinx.coroutines.launch

/**
 * Texterkennung: gescanntes Dokument (PDF, EPUB, DOCX, JPG/PNG) oder einen Ordner mit Bildern erkennen, danach prüfen: oben das
 * Seitenbild mit der Zeile, in der der Cursor steht (rot umrahmt), darunter der Text; Wörter, die das Wörterbuch nicht kennt, sind
 * markiert. Speichern (auch ohne Bilder) oder gleich übersetzen.
 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun OcrScreen(
    state: UiState, vm: MainViewModel, snackbar: SnackbarHostState,
    onBack: () -> Unit, onSettings: () -> Unit, onTranslate: () -> Unit,
) {
    var showFormats by remember { mutableStateOf(false) }
    var pendingFormat by remember { mutableStateOf<ExportFormat?>(null) }
    var showReplace by remember { mutableStateOf(false) }
    var bigImage by remember { mutableStateOf(false) }
    val installed = remember(state.ocrVersion) { vm.installedOcrLanguages() }
    val fileLauncher = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri -> if (uri != null) vm.recognizeFile(uri) }
    val folderLauncher = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri -> if (uri != null) vm.recognizeFolder(uri) }
    val saveLauncher = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("*/*")) { uri ->
        pendingFormat?.let { format -> if (uri != null) vm.exportOcr(format, uri) }
        pendingFormat = null
    }
    val ocr = state.ocr
    val hasText = ocr.text.isNotBlank()
    val scope = rememberCoroutineScope()
    // gerade geprüftes Wort (◀/▶): wird in einer Karte mit Kontext gezeigt und dort korrigiert, ohne die Tastatur über den Text zu legen
    var current by remember { mutableStateOf<OcrProblem?>(null) }
    var correction by remember { mutableStateOf("") }
    LaunchedEffect(ocr.problems) { current = current?.let { c -> ocr.problems.firstOrNull { it.start == c.start && it.word == c.word } } }

    // Eingabefeld mit eigener Auswahl (für „nächstes unbekanntes Wort“); der Text kommt aus dem ViewModel
    var field by remember { mutableStateOf(TextFieldValue(ocr.text)) }
    LaunchedEffect(ocr.text) { if (ocr.text != field.text) field = TextFieldValue(ocr.text, TextRange(minOf(field.selection.start, ocr.text.length))) }

    // Nach der Erkennung zählt der Platz: Datei/Bildordner wandern in die Titelleiste, mit offener Tastatur bleiben nur Bild und Korrektur
    val keyboard = WindowInsets.isImeVisible
    val reviewing = hasText && !state.running
    fun pickFile() = fileLauncher.launch(arrayOf("application/pdf", "application/epub+zip", "image/jpeg", "image/png",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))

    Scaffold(
        snackbarHost = { SnackbarHost(snackbar) },
        topBar = {
            TopAppBar(
                title = { Text(if (reviewing) "OCR" else "Texterkennung (OCR)") },
                navigationIcon = { IconButton(onClick = onBack) { Text("←", style = MaterialTheme.typography.titleLarge) } },
                actions = {
                    if (reviewing && !keyboard) {
                        TextButton(onClick = ::pickFile) { Text("Datei…") }
                        TextButton(onClick = { folderLauncher.launch(null) }) { Text("Ordner…") }
                    }
                },
            )
        },
    ) { padding ->
        Column(Modifier.fillMaxSize().padding(padding).imePadding().padding(horizontal = 12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            if (installed.isEmpty()) {
                Text("Für die Texterkennung fehlt noch eine Sprachdatei.", color = MaterialTheme.colorScheme.error)
                Button(onClick = onSettings) { Text("Sprachen laden (Einstellungen)") }
            } else if (!hasText) {
                val names = OcrLanguages.ordered(state.config.ocrLanguages, installed, state.config.langSource)
                    .mapNotNull { OcrLanguages.byCode(it)?.title }
                Text("Sprachen: ${names.joinToString()}", style = MaterialTheme.typography.bodySmall)
            }
            if (!reviewing) Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = ::pickFile, enabled = !state.running && installed.isNotEmpty(), modifier = Modifier.weight(1f)) { Text("Datei…") }
                Button(onClick = { folderLauncher.launch(null) }, enabled = !state.running && installed.isNotEmpty(), modifier = Modifier.weight(1f)) {
                    Text("Bildordner…")
                }
                if (state.running) OutlinedButton(onClick = vm::cancel) { Text("Abbrechen") }
            }
            if (state.running || !hasText) {
                Text(state.status, style = MaterialTheme.typography.bodySmall)
                LinearProgressIndicator(progress = { state.progress }, modifier = Modifier.fillMaxWidth())
            }
            if (ocr.info.isNotEmpty() && !hasText) Text(ocr.info, style = MaterialTheme.typography.bodySmall)
            if (hasText) {
                // Tastatur offen und Korrekturkarte da: das Bild bekommt den ganzen restlichen Platz, das große Textfeld weicht
                val cardOnly = keyboard && current != null
                if (!keyboard) {
                    val language = ocr.language?.let { " (${Languages.displayName(it)})" }.orEmpty()
                    Text("${ocr.sourceName}$language · ${ocr.quality}", style = MaterialTheme.typography.bodySmall)
                    if (ocr.wordsMissing && state.download == null) {
                        OutlinedButton(onClick = vm::downloadOcrLanguages, enabled = !state.running) { Text("Wörterliste laden") }
                    }
                    state.download?.let { d ->
                        Text(d.title, style = MaterialTheme.typography.bodySmall)
                        LinearProgressIndicator(progress = { if (d.total > 0) d.done.toFloat() / d.total else 0f }, modifier = Modifier.fillMaxWidth())
                    }
                }
                if (ocr.views > 0) {
                    if (!keyboard) Row(verticalAlignment = Alignment.CenterVertically) {
                        TextButton(onClick = { vm.ocrShowPage(ocr.page - 1) }, enabled = ocr.page > 0) { Text("◀") }
                        Text("Seite ${ocr.page + 1}/${ocr.views}", style = MaterialTheme.typography.bodySmall)
                        TextButton(onClick = { vm.ocrShowPage(ocr.page + 1) }, enabled = ocr.page < ocr.views - 1) { Text("▶") }
                        TextButton(onClick = { bigImage = !bigImage }) { Text(if (bigImage) "Bild kleiner" else "Bild größer") }
                    }
                    val imageModifier = when {
                        cardOnly -> Modifier.fillMaxWidth().weight(1f)
                        keyboard -> Modifier.fillMaxWidth().height(160.dp)
                        else -> Modifier.fillMaxWidth().height(if (bigImage) 480.dp else 240.dp)
                    }
                    // die Ansicht selbst übergeben: sonst bleibt nach einer neuen Erkennung das alte Bild stehen (gleiche Seitennummer)
                    vm.ocrView(ocr.page)?.let { view -> PageImage(vm, ocr.page, view, ocr.mark, imageModifier) }
                }
                fun jump(direction: Int) {
                    val from = current?.start ?: field.selection.start
                    val range = vm.ocrJump(direction, from) ?: return
                    current = vm.state.value.ocr.problems.firstOrNull { it.start == range.first }
                    correction = current?.word.orEmpty()
                    field = field.copy(selection = TextRange(range.first))
                }
                if (!keyboard) Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(2.dp)) {
                    TextButton(onClick = { jump(-1) }, enabled = ocr.problems.isNotEmpty()) { Text("◀ Unbekannt") }
                    TextButton(onClick = { jump(1) }, enabled = ocr.problems.isNotEmpty()) { Text("Unbekannt ▶") }
                    TextButton(onClick = { showReplace = true }, enabled = !state.running) { Text("Ersetzen…") }
                }
                current?.let { problem ->
                    Card(Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Text(contextOf(ocr.text, problem), style = MaterialTheme.typography.bodyMedium)
                            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                OutlinedTextField(correction, { correction = it }, singleLine = true, label = { Text("Korrektur") },
                                    modifier = Modifier.weight(1f))
                                Button(onClick = {
                                    vm.replaceOcrRange(problem.start, problem.end, problem.word, correction)
                                    current = null
                                    field = field.copy(selection = TextRange(problem.start + correction.length))
                                    jump(1)
                                }, enabled = correction.isNotBlank() && !state.running) { Text("Übernehmen") }
                            }
                            Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                TextButton(onClick = { vm.addOcrWord(problem.word); current = null; jump(1) }) {
                                    Text("Ist richtig: ins Wörterbuch")
                                }
                                TextButton(onClick = { jump(1) }) { Text("Überspringen") }
                            }
                        }
                    }
                }
                if (!keyboard) Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(2.dp)) {
                    TextButton(onClick = { showFormats = true }, enabled = !state.running) { Text("Speichern…") }
                    TextButton(onClick = vm::stripOcrImages, enabled = !state.running && imageIds(ocr.text).isNotEmpty()) { Text("Bilder entfernen") }
                    TextButton(onClick = onTranslate, enabled = !state.running) { Text("Übersetzen") }
                }
            }
            if (!(keyboard && current != null && hasText)) OutlinedTextField(
                value = field,
                onValueChange = { value ->
                    val moved = value.selection != field.selection && value.text == field.text && value.selection.collapsed
                    field = value
                    vm.editOcrText(value.text)
                    if (moved) vm.ocrFollow(value.selection.start)
                },
                enabled = !state.running,
                label = { Text("Erkannter Text (korrigierbar)") },
                visualTransformation = ProblemHighlight(ocr.problems, MaterialTheme.colorScheme.errorContainer, current, Color(0xFFFFB000)),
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
    if (showReplace) {
        ReplaceDialog(selectedWord(field, ocr.problems), onDismiss = { showReplace = false }) { old, new ->
            showReplace = false
            val count = vm.replaceOcrWord(old, new)
            scope.launch { snackbar.showSnackbar("$count Stelle(n) ersetzt.") }
        }
    }
}

/** Ausgewählter Text, sonst das markierte Wort unter dem Cursor. */
private fun selectedWord(field: TextFieldValue, problems: List<OcrProblem>): String {
    val sel = field.selection
    if (!sel.collapsed) return field.text.substring(minOf(sel.start, sel.end), maxOf(sel.start, sel.end)).trim()
    return problems.firstOrNull { sel.start in it.start..it.end }?.word.orEmpty()
}

/**
 * Seitenbild mit rot umrahmter Zeile. Zoomen mit zwei Fingern, verschieben mit einem, Doppeltipp: auf die umrahmte Zeile zoomen bzw.
 * zurück. Bei vergrößertem Bild rückt eine neu umrahmte Zeile in die Mitte.
 */
@Composable
private fun PageImage(vm: MainViewModel, page: Int, view: app.aitranslator.core.PageView, mark: app.aitranslator.core.PageLine?, modifier: Modifier) {
    val bitmap by produceState<ImageBitmap?>(null, view) { value = vm.ocrPreview(page) }
    var scale by remember(view) { mutableStateOf(1f) }
    var offset by remember(view) { mutableStateOf(Offset.Zero) }
    var pageSize by remember { mutableStateOf(IntSize.Zero) } // Größe des Seitenbilds ohne Zoom
    fun clamp(o: Offset, s: Float) = Offset(
        o.x.coerceIn(-(s - 1) * pageSize.width / 2, (s - 1) * pageSize.width / 2),
        o.y.coerceIn(-(s - 1) * pageSize.height / 2, (s - 1) * pageSize.height / 2),
    )
    /** Verschiebung, die die Zeile bei Zoom [s] in die Mitte bringt. */
    fun centerOn(line: app.aitranslator.core.PageLine, s: Float): Offset {
        val f = pageSize.width / view.width
        val cx = ((line.x0 + line.x1) / 2 * f - pageSize.width / 2).toFloat()
        val cy = ((line.y0 + line.y1) / 2 * f - pageSize.height / 2).toFloat()
        return clamp(Offset(-cx * s, -cy * s), s)
    }
    LaunchedEffect(mark, pageSize) { if (mark != null && scale > 1.01f && pageSize != IntSize.Zero) offset = centerOn(mark, scale) }
    Box(
        modifier.background(Color(0xFF808080)).clipToBounds()
            .pointerInput(view) {
                detectTransformGestures { _, pan, zoom, _ ->
                    val s = (scale * zoom).coerceIn(1f, 8f)
                    offset = clamp(offset * (s / scale) + pan, s)
                    scale = s
                }
            }
            .pointerInput(view, mark) {
                detectTapGestures(onDoubleTap = {
                    if (scale > 1.01f) { scale = 1f; offset = Offset.Zero }
                    else { scale = 3f; offset = mark?.let { centerOn(it, 3f) } ?: Offset.Zero }
                })
            },
        contentAlignment = Alignment.Center,
    ) {
        val image = bitmap ?: return@Box
        Box(
            Modifier.aspectRatio((view.width / view.height).toFloat()).onSizeChanged { pageSize = it }
                .graphicsLayer { scaleX = scale; scaleY = scale; translationX = offset.x; translationY = offset.y },
        ) {
            Image(image, contentDescription = "Seite ${page + 1}", contentScale = ContentScale.FillBounds, modifier = Modifier.fillMaxSize())
            if (mark != null) {
                androidx.compose.foundation.Canvas(Modifier.fillMaxSize()) {
                    val f = (size.width / view.width).toFloat()
                    drawRect(
                        Color.Red, topLeft = Offset((mark.x0 * f).toFloat() - 4, (mark.y0 * f).toFloat() - 4),
                        size = Size(((mark.x1 - mark.x0) * f).toFloat() + 8, ((mark.y1 - mark.y0) * f).toFloat() + 8), style = Stroke(width = 4f),
                    )
                }
            }
        }
    }
}

/** Das Wort mit etwa einer Zeile Text davor und danach, das Wort fett. */
private fun contextOf(text: String, p: OcrProblem): AnnotatedString {
    val from = maxOf(0, p.start - 50)
    val to = minOf(text.length, p.end + 50)
    return androidx.compose.ui.text.buildAnnotatedString {
        if (from > 0) append("…")
        append(text.substring(from, p.start).replace('\n', ' '))
        pushStyle(SpanStyle(fontWeight = androidx.compose.ui.text.font.FontWeight.Bold, background = Color(0xFFFFB000)))
        append(text.substring(p.start, minOf(p.end, text.length)))
        pop()
        append(text.substring(minOf(p.end, text.length), to).replace('\n', ' '))
        if (to < text.length) append("…")
    }
}

/** Unbekannte Wörter im Eingabefeld hinterlegen, das gerade geprüfte kräftiger (Länge bleibt gleich: Identitäts-Abbildung). */
private class ProblemHighlight(
    private val problems: List<OcrProblem>, private val color: Color, private val current: OcrProblem?, private val currentColor: Color,
) : VisualTransformation {
    override fun filter(text: AnnotatedString): TransformedText {
        val builder = AnnotatedString.Builder(text)
        for (p in problems) {
            if (p.end <= text.length && text.text.regionMatches(p.start, p.word, 0, p.word.length)) {
                builder.addStyle(SpanStyle(background = if (p == current) currentColor else color), p.start, p.end)
            }
        }
        return TransformedText(builder.toAnnotatedString(), OffsetMapping.Identity)
    }

    override fun equals(other: Any?) = other is ProblemHighlight && other.problems == problems && other.current == current
    override fun hashCode() = problems.hashCode() * 31 + (current?.hashCode() ?: 0)
}

@Composable
private fun ReplaceDialog(initial: String, onDismiss: () -> Unit, onReplace: (String, String) -> Unit) {
    var old by remember { mutableStateOf(initial) }
    var new by remember { mutableStateOf(initial) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Überall ersetzen") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(old, { old = it }, label = { Text("Wort") }, singleLine = true)
                OutlinedTextField(new, { new = it }, label = { Text("ersetzen durch") }, singleLine = true)
            }
        },
        confirmButton = { TextButton(onClick = { onReplace(old, new) }, enabled = old.isNotBlank()) { Text("Ersetzen") } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Abbrechen") } },
    )
}
