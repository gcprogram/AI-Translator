"""Sicherungsdatei einer Übersetzung (spiegelt SessionFileTest der Android-App)."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from translator.chunking import Chunk
from translator.images import ImageAsset
from translator.session import (SESSION_FORMAT, SessionData, SessionFileError, SessionSection, read_session, write_session)


def sample() -> SessionData:
    return SessionData(
        document_name="Buch.epub", lang_source="en", lang_target="de", total=5, glossary="Orc: Ork\nElf: Elf",
        sections=[SessionSection(1, "Hello “world”.\n\nSecond.", "Hallo „Welt“.\n\nZweite.", ["Repariert: x"]),
                  SessionSection(2, "[[Bild 1]]\n\nText.", "[[Bild 1]]\n\nText.")],
        pending=[Chunk(3, "Three."), Chunk(4, "Four.\n\nMore.")],
        images={1: ImageAsset(b"\x01\x02\x03\x04", "image/png"), 7: ImageAsset(b"\x09\x08", "image/jpeg")})


class SessionFileTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "s.aitrans.zip"

    def test_round_trip_keeps_everything(self):
        write_session(self.path, sample())
        self.assertEqual(read_session(self.path), sample())

    def test_empty_session_round_trips(self):
        write_session(self.path, SessionData())
        self.assertEqual(read_session(self.path), SessionData())

    def test_reads_the_layout_written_by_the_android_apps(self):
        """Gleicher Aufbau wie SessionFile.kt: session.json mit diesen Schlüsseln, Bilder unter images/."""
        document = {"format": SESSION_FORMAT, "version": 1, "documentName": "A", "langSource": "en", "langTarget": "de", "total": 2,
                    "glossary": "", "sections": [{"index": 1, "source": "S", "translation": "T", "warnings": []}],
                    "pending": [{"index": 2, "text": "P"}]}
        with zipfile.ZipFile(self.path, "w") as archive:
            archive.writestr("session.json", json.dumps(document))
            archive.writestr("images/3.png", b"png")
        data = read_session(self.path)
        self.assertEqual((data.document_name, data.total, data.sections[0].translation, data.pending[0].text), ("A", 2, "T", "P"))
        self.assertEqual(data.images, {3: ImageAsset(b"png", "image/png")})

    def _write_zip(self, entries: dict[str, str]) -> None:
        with zipfile.ZipFile(self.path, "w") as archive:
            for name, content in entries.items():
                archive.writestr(name, content)

    def test_foreign_and_broken_files_are_rejected_with_a_clear_message(self):
        self.path.write_bytes(b"kein zip")
        with self.assertRaisesRegex(SessionFileError, "keine Sicherungsdatei"):
            read_session(self.path)
        self._write_zip({"x.txt": "1"})
        with self.assertRaisesRegex(SessionFileError, "keine Sicherungsdatei"):
            read_session(self.path)
        self._write_zip({"session.json": "{nope"})
        with self.assertRaisesRegex(SessionFileError, "beschädigt"):
            read_session(self.path)
        self._write_zip({"session.json": json.dumps({"format": "x"})})
        with self.assertRaisesRegex(SessionFileError, "keine Sicherungsdatei"):
            read_session(self.path)
        self._write_zip({"session.json": json.dumps({"format": SESSION_FORMAT, "version": 99})})
        with self.assertRaisesRegex(SessionFileError, "neueren Version"):
            read_session(self.path)
        self._write_zip({"session.json": json.dumps({"format": SESSION_FORMAT, "version": 1, "sections": [{"index": 1}]})})
        with self.assertRaisesRegex(SessionFileError, "beschädigt"):
            read_session(self.path)


if __name__ == "__main__":
    unittest.main()
