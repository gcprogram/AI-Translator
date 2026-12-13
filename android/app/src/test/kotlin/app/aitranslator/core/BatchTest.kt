package app.aitranslator.core

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Spiegelt `tests/test_batch.py` im AI-Translator. Dateien liegen hier in einer Map (Pfad → Text) statt auf der Platte. */
private const val ENGLISH = "The fox and the dog went to the house with all of their friends, and they were happy there P%d."
private const val GERMAN = "Der Fuchs und der Hund gingen mit allen ihren Freunden zum Haus, und sie waren dort glücklich Ü%d."

private fun english(vararg numbers: Int) = numbers.joinToString("\n\n") { ENGLISH.format(it) }

/** Übersetzt jeden Absatz „… P3.“ zu „… Ü3.“; [drop] lässt Absätze weg, [fail] wirft für Absätze einen Fehler. */
private fun batchBackend(drop: Set<Int> = emptySet(), fail: Pair<Set<Int>, Exception>? = null, onCall: ((Int) -> Unit)? = null): FakeBackend {
    var calls = 0
    return FakeBackend { prompt, _ ->
        onCall?.invoke(++calls)
        val numbers = Regex("P(\\d+)\\.").findAll(prompt.substringAfterLast("<start_of_turn>user")).map { it.groupValues[1].toInt() }.toList()
        if (fail != null && numbers.any { it in fail.first }) throw fail.second
        Completion(numbers.filter { it !in drop }.joinToString("\n\n") { GERMAN.format(it) }, "stop")
    }
}

class BatchTest {
    private val config = Config(model = "google.translategemma-4b-it", langSource = "en", langTarget = "de").sanitized()

    private fun files() = linkedMapOf(
        "a.md" to "# The Fox P0.\n\n" + english(1, 2),
        "unter/b.txt" to english(3, 4, 5),
        "leer.txt" to "   \n",
        "deutsch.txt" to "Der Fuchs und der Hund gingen mit allen ihren Freunden zu dem Haus, und sie waren dort sehr glücklich, " +
            "denn es war ein schöner Tag und die Sonne schien über dem Garten, in dem die Kinder spielten.",
        "alt (de).txt" to english(9),
    )

    private class Run(val result: BatchResult, val written: Map<String, String>)

    private suspend fun run(
        backend: FakeBackend, files: Map<String, String> = files(), existing: Map<String, String> = emptyMap(),
        extension: String = "txt", overwrite: Boolean = false, fromFolder: Boolean = true,
        onProgress: ((Int, Int, String) -> Unit)? = null,
    ): Run {
        val written = existing.toMutableMap()
        val plan = if (fromFolder) Batch.planTargets(Batch.findDocuments(files.keys.toList(), listOf("md", "txt", "pdf")), extension, "de")
        else Batch.planTargets(files.keys.toList(), extension, "de")
        val result = runBatch(
            plan, config, emptyMap(), { TranslationPipeline(backend, it) },
            read = { path -> if (path.endsWith(".pdf")) throw IllegalStateException("kein pdf") else files.getValue(path) to ImageCollector() },
            write = { target, doc -> written[target] = doc.text },
            targetExists = { it in written }, fromFolder = fromFolder, overwrite = overwrite, onProgress = onProgress,
        )
        return Run(result, written)
    }

    @Test
    fun targetsAndNames() {
        assertEquals("Bücher (de)", Batch.defaultFolderName("Bücher", "de"))
        assertTrue(Batch.isTranslationName("x/Roman (de).docx", "de"))
        assertFalse(Batch.isTranslationName("x/Roman (en).docx", "de"))
        val found = Batch.findDocuments(
            listOf("b.txt", "unter/d.md", "a.md", "a.html", "notiz.xyz", "~\$sperre.docx", ".versteckt/c.md", "Bücher (de)/a (de).docx", "kaputt.pdf"),
            listOf("md", "txt", "html", "docx", "pdf"), exclude = "Bücher (de)",
        )
        assertEquals(listOf("a.html", "a.md", "b.txt", "kaputt.pdf", "unter/d.md"), found)
        assertEquals(listOf("a.html", "a.md", "b.txt", "kaputt.pdf"), Batch.findDocuments(found, listOf("md", "txt", "html", "pdf"), recursive = false))
        val plan = Batch.planTargets(found, "docx", "de")
        assertTrue("a.html" to "a (de).docx" in plan)
        assertTrue("a.md" to "a (md) (de).docx" in plan)
        assertTrue("unter/d.md" to "unter/d (de).docx" in plan)
    }

    @Test
    fun translatesFolderAndSkipsWhatNeedsNoTranslation() = runTest {
        val progress = mutableListOf<Pair<Int, Int>>()
        val (result, written) = run(batchBackend(), onProgress = { i, n, _ -> progress += i to n }).let { it.result to it.written }
        assertEquals(result.report(), 2, result.translated.size)
        val a = written.getValue("a (de).txt")
        assertTrue(a.contains("Ü1.") && a.contains("Ü2.") && !a.contains("P1"))
        assertTrue(written.getValue("unter/b (de).txt").contains("Ü5."))
        val skipped = result.skipped.toMap()
        assertTrue(skipped.getValue("leer.txt").contains("kein lesbarer Text"))
        assertTrue(skipped.getValue("deutsch.txt").contains("schon in der Zielsprache"))
        assertTrue(skipped.getValue("alt (de).txt").contains("schon eine Übersetzung"))
        assertEquals(5 to 5, progress.last())
        assertTrue(result.report(), result.report().startsWith("2 übersetzt, 3 übersprungen, 0 Fehler."))
    }

    @Test
    fun existingTargetsAreKeptUnlessOverwrite() = runTest {
        val kept = run(batchBackend(), existing = mapOf("unter/b (de).txt" to "alt"))
        assertTrue("unter/b.txt" to "Zieldatei vorhanden" in kept.result.skipped)
        assertEquals("alt", kept.written["unter/b (de).txt"])
        val replaced = run(batchBackend(), existing = mapOf("unter/b (de).txt" to "alt"), overwrite = true)
        assertTrue(replaced.written.getValue("unter/b (de).txt").contains("Ü3."))
    }

    @Test
    fun singleFileGetsLanguageInNameAndSecondRunSkipsResults() = runTest {
        val single = run(batchBackend(), files = mapOf("a.md" to files().getValue("a.md")), extension = "md", fromFolder = false)
        assertEquals(listOf("a.md" to "a (de).md"), single.result.translated)
        val translated = single.written.getValue("a (de).md")
        assertTrue(translated, translated.startsWith("# ") && "Ü0." in translated && "Ü2." in translated)
        // zweiter Lauf im selben Ordner: die Übersetzung liegt jetzt neben dem Original
        val again = run(batchBackend(), files = mapOf("a.md" to files().getValue("a.md"), "a (de).md" to translated),
            existing = single.written, extension = "md")
        val skipped = again.result.skipped.toMap()
        assertTrue(skipped.getValue("a (de).md").contains("schon eine Übersetzung"))
        assertTrue(skipped.getValue("a.md").contains("Zieldatei vorhanden"))
    }

    @Test
    fun openNotesAreReportedPerFile() = runTest {
        val result = run(batchBackend(drop = setOf(4))).result
        assertEquals(2, result.translated.size)
        val notes = result.notes.toMap()
        assertTrue(notes.toString(), notes.getValue("unter/b.txt").any { "Absatzzahl" in it })
        assertFalse("a.md" in notes)
        assertTrue(result.report().contains("Hinweise (bitte prüfen):"))
    }

    @Test
    fun errorInOneFileDoesNotStopTheRun() = runTest {
        val result = run(batchBackend(fail = setOf(3) to LlmException("Anfrage zu groß")), files = files() + ("kaputt.pdf" to "")).result
        assertEquals(listOf("a.md"), result.translated.map { it.first })
        val errors = result.errors.toMap()
        assertTrue("kaputt.pdf" in errors)
        assertEquals("Anfrage zu groß", errors["unter/b.txt"])
        assertEquals("", result.stopped)
    }

    @Test
    fun unreachableServerStopsTheRun() = runTest {
        val result = run(batchBackend(fail = setOf(1, 2, 3) to LlmException("Verbindung abgelehnt", transient = true))).result
        assertEquals(1, result.errors.size)
        assertEquals("Server nicht erreichbar", result.stopped)
        assertTrue(result.report().contains("Lauf angehalten"))
    }

    @Test
    fun cancelMidFileKeepsNothingHalfDone() = runTest {
        val run = run(batchBackend(onCall = { throw CancellationException("abgebrochen") }))
        assertTrue(run.result.cancelled)
        assertEquals("a.md", run.result.unfinished)
        assertFalse("a (de).txt" in run.written)
        assertTrue(run.result.report().contains("abgebrochen"))
    }

    @Test
    fun emptyReport() {
        assertEquals("0 übersetzt, 0 übersprungen, 0 Fehler.", BatchResult().report())
    }
}
