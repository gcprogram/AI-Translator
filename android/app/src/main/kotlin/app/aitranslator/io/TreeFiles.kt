package app.aitranslator.io

import android.content.ContentResolver
import android.net.Uri
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document

/**
 * Dateien in einem über `OpenDocumentTree` gewählten Ordner, angesprochen über Pfade relativ zum Ordner mit „/“ („unter/b.txt“).
 * Für die Stapelübersetzung: auflisten (mit Unterordnern), lesen, Unterordner anlegen und Dateien schreiben oder überschreiben.
 */
class TreeFiles(private val resolver: ContentResolver, private val tree: Uri) {
    private val rootId: String = DocumentsContract.getTreeDocumentId(tree)
    private val dirIds = mutableMapOf("" to rootId)

    private data class Child(val id: String, val name: String, val isDir: Boolean)

    private fun children(parentId: String): List<Child> {
        val uri = DocumentsContract.buildChildDocumentsUriUsingTree(tree, parentId)
        val result = mutableListOf<Child>()
        resolver.query(uri, arrayOf(Document.COLUMN_DOCUMENT_ID, Document.COLUMN_DISPLAY_NAME, Document.COLUMN_MIME_TYPE), null, null, null)?.use { c ->
            while (c.moveToNext()) {
                val id = c.getString(0) ?: continue
                result += Child(id, c.getString(1).orEmpty(), c.getString(2) == Document.MIME_TYPE_DIR)
            }
        }
        return result
    }

    /** Name des gewählten Ordners. */
    fun rootName(): String =
        resolver.query(DocumentsContract.buildDocumentUriUsingTree(tree, rootId), arrayOf(Document.COLUMN_DISPLAY_NAME), null, null, null)
            ?.use { if (it.moveToFirst()) it.getString(0) else null }
            ?: rootId.substringAfterLast('/').substringAfterLast(':')

    /** Alle Dateien (Pfad → Dokument-ID); mit [recursive] auch in Unterordnern. Versteckte Ordner werden nicht betreten. */
    fun listFiles(recursive: Boolean, below: String = ""): Map<String, String> {
        val found = linkedMapOf<String, String>()
        fun walk(parentId: String, prefix: String) {
            for (child in children(parentId)) {
                val path = prefix + child.name
                if (child.isDir) {
                    dirIds[path] = child.id
                    if (recursive && !child.name.startsWith(".")) walk(child.id, "$path/")
                } else {
                    found[path] = child.id
                }
            }
        }
        walk(dirId(below, create = false) ?: return found, if (below.isEmpty()) "" else "$below/")
        return found
    }

    private fun dirId(path: String, create: Boolean): String? {
        dirIds[path]?.let { return it }
        val parentPath = path.substringBeforeLast('/', "")
        val name = path.substringAfterLast('/')
        val parentId = dirId(parentPath, create) ?: return null
        val existing = children(parentId).firstOrNull { it.isDir && it.name == name }?.id
        val id = existing ?: if (create) {
            DocumentsContract.createDocument(resolver, DocumentsContract.buildDocumentUriUsingTree(tree, parentId), Document.MIME_TYPE_DIR, name)
                ?.let(DocumentsContract::getDocumentId)
        } else null
        if (id != null) dirIds[path] = id
        return id
    }

    /** Dokument-ID einer Datei oder null. */
    fun find(path: String): String? {
        val dir = dirId(path.substringBeforeLast('/', ""), create = false) ?: return null
        val name = path.substringAfterLast('/')
        return children(dir).firstOrNull { !it.isDir && it.name == name }?.id
    }

    fun read(id: String): ByteArray =
        resolver.openInputStream(DocumentsContract.buildDocumentUriUsingTree(tree, id))?.use { it.readBytes() }
            ?: throw IllegalStateException("cannot open $id")

    /** Schreibt [path] (legt Unterordner an, überschreibt eine vorhandene Datei). */
    fun write(path: String, mime: String, block: (java.io.OutputStream) -> Unit) {
        val id = find(path) ?: run {
            val dir = dirId(path.substringBeforeLast('/', ""), create = true) ?: throw IllegalStateException("cannot create folder for $path")
            DocumentsContract.createDocument(resolver, DocumentsContract.buildDocumentUriUsingTree(tree, dir), mime, path.substringAfterLast('/'))
                ?.let(DocumentsContract::getDocumentId) ?: throw IllegalStateException("cannot create $path")
        }
        val out = resolver.openOutputStream(DocumentsContract.buildDocumentUriUsingTree(tree, id), "wt")
            ?: throw IllegalStateException("cannot write $path")
        out.use(block)
    }
}
