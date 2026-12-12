"""LLM-Server mit eigener Zertifizierungsstelle (llm-server: ./llm.sh cert, Datei llm-ca.crt): Der LLMClient vertraut zusätzlich zum System der
angegebenen CA, prüft die Adresse und meldet Zertifikatsfehler verständlich. Zertifikate erzeugt die openssl-Kommandozeile
(ohne sie werden die Tests übersprungen)."""
import http.server
import json
import shutil
import ssl
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from translator.config import Config
from translator.llm_client import LLMClient, LLMError

OPENSSL = shutil.which("openssl")


def _openssl(*args: str, cwd: Path) -> None:
    subprocess.run([OPENSSL, *args], check=True, capture_output=True, cwd=cwd)


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({"data": [{"id": "qwen"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@unittest.skipUnless(OPENSSL, "openssl nicht gefunden")
class OwnCaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.dir, True)
        d = cls.dir

        def ca(name: str) -> None:
            _openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "30",
                     "-keyout", f"{name}.key", "-out", f"{name}.crt", "-subj", f"/CN={name}",
                     "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign", cwd=d)
        ca("ca")
        ca("fremd")
        _openssl("req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                 "-keyout", "server.key", "-out", "server.csr", "-subj", "/CN=llm-server", cwd=d)
        (d / "ext").write_text("basicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1\n")
        _openssl("x509", "-req", "-in", "server.csr", "-CA", "ca.crt", "-CAkey", "ca.key", "-set_serial", "7", "-days", "30",
                 "-extfile", "ext", "-out", "server.crt", cwd=d)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(d / "server.crt"), str(d / "server.key"))
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.server.socket = context.wrap_socket(cls.server.socket, server_side=True)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        cls.url = f"https://127.0.0.1:{cls.server.server_address[1]}"  # der Übersetzer hängt /v1 selbst an

    def test_server_with_our_ca_is_trusted(self):
        self.assertEqual(LLMClient(self.url, "t", str(self.dir / "ca.crt")).list_models(), ["qwen"])

    def test_without_ca_the_server_is_not_trusted_and_the_message_says_what_to_do(self):
        with self.assertRaises(LLMError) as ctx:
            LLMClient(self.url, "t").list_models()
        self.assertIn("nicht vertraut", str(ctx.exception))
        self.assertIn("llm-ca.crt", str(ctx.exception))

    def test_certificate_problems_are_not_transient(self):
        # ein neuer Versuch ändert am Zertifikat nichts: die Pipeline soll nicht minutenlang wiederholen
        with self.assertRaises(LLMError) as ctx:
            LLMClient(self.url, "t").list_models()
        self.assertFalse(ctx.exception.transient)

    def test_own_ca_is_added_to_the_system_certificates(self):
        """Öffentliche Anbieter bleiben mit eingetragener CA erreichbar: die certifi-Liste bleibt drin, die CA kommt dazu."""
        import requests.certs
        bundle = Path(LLMClient(self.url, "t", str(self.dir / "ca.crt"))._verify()).read_text()
        self.assertIn(Path(requests.certs.where()).read_text().strip()[-200:], bundle)
        self.assertIn((self.dir / "ca.crt").read_text().strip(), bundle)

    def test_foreign_ca_is_rejected(self):
        with self.assertRaises(LLMError) as ctx:
            LLMClient(self.url, "t", str(self.dir / "fremd.crt")).list_models()
        self.assertIn("nicht vertraut", str(ctx.exception))

    def test_wrong_address_names_llm_sh_cert(self):
        url = self.url.replace("127.0.0.1", "localhost")  # steht nicht im Zertifikat
        with self.assertRaises(LLMError) as ctx:
            LLMClient(url, "t", str(self.dir / "ca.crt")).list_models()
        self.assertIn("gilt nicht für localhost", str(ctx.exception))
        self.assertIn("./llm.sh cert", str(ctx.exception))

    def test_missing_ca_file_is_reported(self):
        with self.assertRaises(LLMError) as ctx:
            LLMClient(self.url, "t", str(self.dir / "gibtsnicht.crt")).list_models()
        self.assertIn("CA-Datei nicht gefunden", str(ctx.exception))

    def test_plain_http_to_a_tls_port_is_an_ordinary_error(self):
        with self.assertRaises(LLMError):
            LLMClient(self.url.replace("https:", "http:"), "t").list_models()


class ConfigTest(unittest.TestCase):
    def test_ca_cert_is_saved_loaded_and_trimmed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            cfg = Config(ca_cert="  C:/x/llm-ca.crt ")
            cfg.save(path)
            self.assertEqual(Config.load(path).ca_cert, "C:/x/llm-ca.crt")
            self.assertEqual(Config.load(Path(tmp) / "fehlt.json").ca_cert, "")


if __name__ == "__main__":
    unittest.main()
