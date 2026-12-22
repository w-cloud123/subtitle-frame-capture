from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from zipfile import ZipFile

from app.core.model_recovery import (
    ARCHIVE_NAME, MANIFEST_NAME, MODEL_FILES, ModelRecoveryError, file_sha256,
    missing_model_files, restore_missing_models,
)
from app.core.paths import AppPaths
from app.ui.search_api import SearchApi


class ModelRecoveryTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory(prefix="模型 恢复 ")))
        self.program = root / "台词检索"
        self.program.mkdir()
        self.archive = root / ARCHIVE_NAME
        self.requests = []
        self.body = b""
        self.write_archive()

        class ModelHandler(BaseHTTPRequestHandler):
            def do_GET(handler):
                self.requests.append(handler.path)
                handler.send_response(200)
                handler.send_header("Content-Length", str(len(self.body)))
                handler.end_headers()
                handler.wfile.write(self.body)

            def log_message(handler, *args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), ModelHandler)
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}/{ARCHIVE_NAME}"
        self.write_manifest()

    def write_archive(self, names=MODEL_FILES):
        with ZipFile(self.archive, "w") as bundle:
            for name in names:
                bundle.writestr(name, self.sample(name))
            bundle.writestr("licenses/e5/LICENSE", "sample attribution")
        self.body = self.archive.read_bytes()

    def write_manifest(self):
        (self.program / MANIFEST_NAME).write_text(json.dumps({
            "url": self.url, "size": len(self.body), "sha256": file_sha256(self.archive),
        }), encoding="utf-8")

    @staticmethod
    def sample(name):
        return f"测试文件 {name}".encode()

    def test_failure_then_retry_restores_only_missing_files(self):
        api = SearchApi(AppPaths(self.program))
        existing = self.program / MODEL_FILES[1]
        existing.parent.mkdir(parents=True)
        existing.write_bytes(b"existing model")
        data_file = self.program / "data/saved-index"
        data_file.parent.mkdir()
        data_file.write_bytes(b"existing index")
        valid = self.body
        self.body = b"\0" * len(valid)

        self.assertEqual(api.model_status(), {"missing": 5, "download_available": True})
        self.assertEqual(self.requests, [])
        with self.assertLogs("app.ui.search_api", "ERROR"):
            self.assertIn("校验失败", api.download_models()["error"])
        self.assertEqual(api.model_status()["missing"], 5)
        self.assertEqual(list(self.program.glob(".model-recovery-*")), [])

        self.body = valid
        self.assertEqual(api.download_models(), {"restored": 5})
        self.assertEqual(api.model_status()["missing"], 0)
        self.assertEqual(api.download_models(), {"restored": 0})
        self.assertEqual(self.requests, [f"/{ARCHIVE_NAME}"] * 2)
        self.assertEqual(existing.read_bytes(), b"existing model")
        self.assertEqual(data_file.read_bytes(), b"existing index")
        self.assertFalse((self.program / "licenses").exists())
        for name in MODEL_FILES:
            if self.program / name != existing:
                self.assertEqual((self.program / name).read_bytes(), self.sample(name))

    def test_incomplete_archive_is_rejected_before_writing_any_model(self):
        self.write_archive(MODEL_FILES[:-1])
        self.write_manifest()
        with self.assertRaisesRegex(ModelRecoveryError, "无法安装模型"):
            restore_missing_models(self.program)
        self.assertEqual(missing_model_files(self.program), list(MODEL_FILES))
        self.assertEqual(list(self.program.glob(".model-recovery-*")), [])

    def test_complete_bundle_needs_no_manifest_or_network(self):
        (self.program / MANIFEST_NAME).unlink()
        for name in MODEL_FILES:
            target = self.program / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self.sample(name))
        self.assertEqual(restore_missing_models(self.program), 0)
        self.assertEqual(self.requests, [])


if __name__ == "__main__":
    unittest.main()
