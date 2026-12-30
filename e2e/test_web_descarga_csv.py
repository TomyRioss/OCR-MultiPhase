import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

REPO = Path(__file__).resolve().parent.parent

CSV_TEXTO = (
    "CBU,CUIT,titular,banco\n"
    "0140000000000000000001,20-12345678-3,TITULAR UNO,Banco Demo\n"
)


def _puerto_libre():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class TestWebDescargaCsv(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="ocr_e2e_csv_"))
        for py in REPO.glob("*.py"):
            shutil.copy2(py, cls.tmp / py.name)
        shutil.copytree(REPO / "templates", cls.tmp / "templates")

        out = cls.tmp / "benchmark_results"
        out.mkdir(parents=True, exist_ok=True)
        (out / "tesseract.csv").write_bytes(CSV_TEXTO.encode("utf-8"))
        history = [
            {
                "fecha": "2026-06-28 20:26:00",
                "duracion_s": 12,
                "engine": "tesseract",
                "n": 1,
            }
        ]
        (out / "history.json").write_text(
            json.dumps(history, ensure_ascii=False), encoding="utf-8"
        )

        cls.port = _puerto_libre()
        env = os.environ.copy()
        env["PORT"] = str(cls.port)
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        cls.log_path = cls.tmp / "server.log"
        cls.log_file = open(cls.log_path, "w", encoding="utf-8")
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        cls.proc = subprocess.Popen(
            [sys.executable, "app.py"],
            cwd=str(cls.tmp),
            env=env,
            stdout=cls.log_file,
            stderr=subprocess.STDOUT,
            **kwargs,
        )
        url = f"http://127.0.0.1:{cls.port}/"
        deadline = time.time() + 25
        listo = False
        while time.time() < deadline:
            if cls.proc.poll() is not None:
                cls.log_file.flush()
                raise RuntimeError(
                    f"app.py terminó antes de iniciar: {cls.log_path.read_text(encoding='utf-8', errors='replace')}"
                )
            try:
                with urllib.request.urlopen(url, timeout=1) as resp:
                    if resp.status == 200:
                        listo = True
                        break
            except Exception:
                time.sleep(0.2)
        if not listo:
            cls.log_file.flush()
            raise RuntimeError(
                f"app.py no respondió en el puerto {cls.port}: "
                f"{cls.log_path.read_text(encoding='utf-8', errors='replace')}"
            )
        cls.url = url
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.browser.close()
        except Exception:
            pass
        try:
            cls.pw.stop()
        except Exception:
            pass
        try:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()
                cls.proc.wait(timeout=5)
        except Exception:
            pass
        try:
            cls.log_file.close()
        except Exception:
            pass
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_historial_descarga_csv_y_excel(self):
        context = self.browser.new_context(
            viewport={"width": 420, "height": 900}, accept_downloads=True
        )
        page = context.new_page()
        page.set_default_timeout(20000)
        page_errors = []
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        try:
            page.goto(self.url, wait_until="load")
            page.locator("nav a", has_text="HISTORIAL").click()
            expect(page.locator(".hist-table")).to_be_visible()
            expect(page.locator(".hist-table tbody tr")).to_have_count(1)

            with page.expect_download() as dl_csv:
                page.locator(".hist-table button", has_text="↓ CSV").click()
            csv_download = dl_csv.value
            self.assertTrue(csv_download.suggested_filename.endswith(".csv"))
            self.assertEqual(
                csv_download.suggested_filename, "Extraccion 28-6 20_26.csv"
            )
            csv_path = csv_download.path()
            self.assertEqual(Path(csv_path).read_bytes(), CSV_TEXTO.encode("utf-8"))

            with page.expect_download() as dl_xlsx:
                page.locator(".hist-table button", has_text="↓ Excel").click()
            xlsx_download = dl_xlsx.value
            self.assertTrue(xlsx_download.suggested_filename.endswith(".xlsx"))
            self.assertEqual(
                xlsx_download.suggested_filename, "Extraccion 28-6 20_26.xlsx"
            )
            xlsx_bytes = Path(xlsx_download.path()).read_bytes()
            self.assertTrue(xlsx_bytes.startswith(b"PK"))

            self.assertEqual(page_errors, [])
        finally:
            context.close()


if __name__ == "__main__":
    unittest.main()
