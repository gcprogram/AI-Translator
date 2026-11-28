"""Lokale Modelle ohne LM Studio: Katalog, Download (Fortsetzen, Größenprüfung), llama-server holen und starten."""
import io
import json
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from translator import engine
from translator.catalog import MODELS, entry_for_file
from translator.downloader import DownloadCancelled, DownloadError, download_file

PAYLOAD = bytes(range(256)) * 4000  # ca. 1 MB


class FileHandler(BaseHTTPRequestHandler):
    routes: dict[str, bytes] = {}
    ranges_supported = True
    truncate = False  # meldet Content-Length, schickt aber weniger (abgerissene Verbindung)

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = self.routes.get(self.path.split("?")[0])
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        start = 0
        header = self.headers.get("Range")
        if header and self.ranges_supported:
            start = int(header.split("=")[1].rstrip("-"))
            if start >= len(body):
                self.send_response(416)
                self.end_headers()
                return
            self.send_response(206)
        else:
            self.send_response(200)
        data = body[start:]
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data[: len(data) // 2] if self.truncate else data)
        if self.truncate:
            self.wfile.flush()
            self.close_connection = True


class ServerCase(unittest.TestCase):
    def setUp(self):
        FileHandler.routes, FileHandler.ranges_supported, FileHandler.truncate = {}, True, False
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), FileHandler)
        self.base = f"http://127.0.0.1:{self.http.server_address[1]}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.http.shutdown)


class DownloadTest(ServerCase):
    def test_downloads_with_progress(self):
        FileHandler.routes["/m.gguf"] = PAYLOAD
        seen = []
        path = download_file(f"{self.base}/m.gguf", self.dir / "m.gguf", on_progress=lambda d, t: seen.append((d, t)))
        self.assertEqual(path.read_bytes(), PAYLOAD)
        self.assertEqual(seen[-1], (len(PAYLOAD), len(PAYLOAD)))
        self.assertFalse((self.dir / "m.gguf.part").exists())

    def test_resumes_a_partial_file(self):
        FileHandler.routes["/m.gguf"] = PAYLOAD
        (self.dir / "m.gguf.part").write_bytes(PAYLOAD[:300_000])
        download_file(f"{self.base}/m.gguf", self.dir / "m.gguf")
        self.assertEqual((self.dir / "m.gguf").read_bytes(), PAYLOAD)

    def test_server_without_range_restarts_from_the_beginning(self):
        FileHandler.routes["/m.gguf"] = PAYLOAD
        FileHandler.ranges_supported = False
        (self.dir / "m.gguf.part").write_bytes(b"alt" * 1000)
        download_file(f"{self.base}/m.gguf", self.dir / "m.gguf")
        self.assertEqual((self.dir / "m.gguf").read_bytes(), PAYLOAD)

    def test_a_cut_off_download_never_gets_the_real_name(self):
        FileHandler.routes["/m.gguf"] = PAYLOAD
        FileHandler.truncate = True
        with self.assertRaises(DownloadError):
            download_file(f"{self.base}/m.gguf", self.dir / "m.gguf")
        self.assertFalse((self.dir / "m.gguf").exists())

    def test_cancel_keeps_the_partial_file_for_later(self):
        FileHandler.routes["/m.gguf"] = PAYLOAD
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(DownloadCancelled):
            download_file(f"{self.base}/m.gguf", self.dir / "m.gguf", cancel=cancel)
        self.assertFalse((self.dir / "m.gguf").exists())

    def test_missing_file_is_a_clear_error(self):
        with self.assertRaisesRegex(DownloadError, "404"):
            download_file(f"{self.base}/gibt-es-nicht", self.dir / "x")


class CatalogTest(unittest.TestCase):
    def test_entries_are_complete_and_https(self):
        self.assertEqual([m.id for m in MODELS], ["translategemma-4b", "translategemma-12b"])
        for m in MODELS:
            self.assertTrue(m.url.startswith("https://huggingface.co/") and m.filename in m.url)
            self.assertTrue(m.filename.endswith(".gguf") and "translategemma" in m.filename.lower())
            self.assertGreater(m.size_bytes, 1_000_000_000)
        self.assertEqual(entry_for_file(MODELS[1].filename), MODELS[1])
        self.assertIsNone(entry_for_file("x.gguf"))


class EngineTest(ServerCase):
    def test_model_list_skips_partial_and_projector_files(self):
        for name in ("a.gguf", "b.gguf.part", "c.mmproj-f16.gguf", "notiz.txt"):
            (self.dir / name).write_bytes(b"x")
        self.assertEqual(engine.local_models(self.dir), ["a.gguf"])
        self.assertEqual(engine.local_models(self.dir / "fehlt"), [])

    def test_release_asset_is_picked_by_suffix_from_the_newest_release(self):
        releases = [{"assets": [{"name": "llama-b2-bin-win-vulkan-x64.zip", "browser_download_url": "u0", "size": 1}]},
                    {"assets": [{"name": "llama-b1-bin-win-cpu-x64.zip", "browser_download_url": "u1", "size": 25}]},
                    {"assets": [{"name": "llama-b0-bin-win-cpu-x64.zip", "browser_download_url": "u2", "size": 25}]}]
        self.assertEqual(engine.pick_release_asset(releases, "bin-win-cpu-x64.zip"), ("llama-b1-bin-win-cpu-x64.zip", "u1", 25))
        with self.assertRaises(DownloadError):
            engine.pick_release_asset([{"assets": []}], "bin-win-cpu-x64.zip")

    def test_zip_with_path_traversal_is_rejected(self):
        archive = self.dir / "evil.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("../draußen.txt", "x")
        with self.assertRaisesRegex(DownloadError, "Ungültiger Eintrag"):
            engine.safe_extract(archive, self.dir / "ziel")
        self.assertFalse((self.dir / "draußen.txt").exists())

    def test_install_engine_downloads_and_unpacks_llama_server(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as zf:
            zf.writestr(engine.SERVER_NAME, "binär")
            zf.writestr("ggml.dll", "x")
        name = f"llama-b9-{engine.asset_suffix()}"
        FileHandler.routes["/releases"] = json.dumps([{"assets": [{"name": name, "browser_download_url": f"{self.base}/{name}", "size": len(buffer.getvalue())}]}]).encode()
        FileHandler.routes[f"/{name}"] = buffer.getvalue()
        exe = engine.install_engine(engine_dir=self.dir / "engine", releases_url=f"{self.base}/releases")
        self.assertEqual(exe.name, engine.SERVER_NAME)
        self.assertEqual(engine.engine_exe(self.dir / "engine"), exe)
        self.assertFalse((self.dir / "engine" / name).exists())  # das ZIP wird nach dem Entpacken gelöscht

    def test_server_command_is_local_single_slot(self):
        command = engine.server_command("llama-server", "m.gguf", 5050, threads=3)
        self.assertEqual(command[:3], ["llama-server", "-m", "m.gguf"])
        for pair in (["--host", "127.0.0.1"], ["--port", "5050"], ["-c", "8192"], ["-np", "1"], ["-t", "3"]):
            self.assertIn(pair[0], command)
            self.assertEqual(command[command.index(pair[0]) + 1], pair[1])

    def test_local_server_starts_waits_for_health_reuses_and_stops(self):
        stub = ("import sys,time\nfrom http.server import BaseHTTPRequestHandler, HTTPServer\n"
                "t0=time.time()\n"
                "class H(BaseHTTPRequestHandler):\n"
                "    def log_message(self,*a): pass\n"
                "    def do_GET(self):\n"
                "        ok=time.time()-t0>1\n"
                "        self.send_response(200 if ok else 503); self.end_headers()\n"
                "HTTPServer(('127.0.0.1', int(sys.argv[1])), H).serve_forever()\n")
        server = engine.LocalServer()
        self.addCleanup(server.stop)
        port = engine.free_port()
        statuses = []
        url = server.ensure("x", self.dir / "m.gguf", on_status=statuses.append, command=[sys.executable, "-c", stub, str(port)], port=port, timeout=20)
        self.assertEqual(url, f"http://127.0.0.1:{port}")
        self.assertTrue(server.running)
        self.assertEqual(statuses, ["Lade Modell m.gguf…"])
        process = server.process
        self.assertEqual(server.ensure("x", self.dir / "m.gguf"), url)  # gleiches Modell: kein Neustart
        self.assertIs(server.process, process)
        server.stop()
        self.assertFalse(server.running)
        self.assertIsNotNone(process.poll())

    def test_local_server_reports_a_crashing_process(self):
        server = engine.LocalServer()
        with self.assertRaisesRegex(DownloadError, "beendet"):
            server.ensure("x", self.dir / "m.gguf", command=[sys.executable, "-c", "raise SystemExit(3)"], port=engine.free_port(), timeout=20)
        self.assertFalse(server.running)


if __name__ == "__main__":
    unittest.main()
