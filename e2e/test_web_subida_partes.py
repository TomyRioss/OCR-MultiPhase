import csv
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
import zipfile
from pathlib import Path

from PIL import Image
from playwright.sync_api import expect, sync_playwright

REPO = Path(__file__).resolve().parent.parent
CHUNK_BYTES = 65536
NOMBRES = ["ficticia_uno.png", "ficticia_dos.png", "ficticia_tres.png"]


def _generar_zip(destino: Path):
    destino.mkdir(parents=True, exist_ok=True)
    rng = random.Random(1234)
    zip_path = destino / "lote_ficticio.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
        for nombre in NOMBRES:
            ancho, alto = 160, 120
            datos = bytes(rng.randrange(256) for _ in range(ancho * alto * 3))
            img = Image.frombytes("RGB", (ancho, alto), datos)
            img_path = destino / nombre
            img.save(img_path)
            zf.write(img_path, arcname=nombre)
    return zip_path


def _puerto_libre():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _leer_csv(path: Path):
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        return list(reader.fieldnames or []), list(reader)


class TestWebSubidaPartes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="ocr_e2e_partes_"))
        for py in REPO.glob("*.py"):
            shutil.copy2(py, cls.tmp / py.name)
        shutil.copytree(REPO / "templates", cls.tmp / "templates")
        cls.zip_path = _generar_zip(cls.tmp / "entrada_ficticia")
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

    def test_zip_grande_por_partes(self):
        context = self.browser.new_context(viewport={"width": 1280, "height": 900})
        context.add_init_script(f"window.OCR_CHUNK_BYTES = {CHUNK_BYTES};")
        page = context.new_page()
        page.set_default_timeout(20000)
        page_errors = []
        chunk_sizes = []

        def _on_request(req):
            if "/upload-chunk" not in req.url:
                return
            largo = req.headers.get("content-length")
            if largo is not None:
                chunk_sizes.append(int(largo))
            else:
                chunk_sizes.append(len(req.post_data_buffer or b""))

        page.on("request", _on_request)
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        try:
            page.goto(self.url, wait_until="load")
            page.wait_for_function(
                "() => !!document.querySelector('[x-data]')?._x_dataStack",
                timeout=15000,
            )

            if page.locator(".model-sel-btn").count() > 0:
                page.locator(".model-sel-btn").click()
                page.locator(".model-drop-item", has_text="Tesseract").click()
            engine = page.evaluate(
                "() => Alpine.$data(document.querySelector('[x-data]')).currentEngine"
            )
            self.assertEqual(engine, "tesseract")

            page.locator("button.primary", has_text="subir archivo").click()
            with page.expect_file_chooser() as fc:
                page.get_by_text("ZIP / imágenes sueltas").click()
            fc.value.set_files([str(self.zip_path)])

            expect(page.locator("#log .term-ok").filter(has_text=re.compile(r"Listo.*tesseract"))).to_be_visible(
                timeout=55000
            )
            expect(page.locator(".status-pill")).to_have_text("listo")

            log_text = page.locator("#log").inner_text()
            self.assertIn("▸ subiendo... (100%)", log_text)
            self.assertNotIn("im?genes", log_text)

            self.assertGreater(len(chunk_sizes), 1, f"POST a /upload-chunk: {chunk_sizes}")
            for tam in chunk_sizes:
                self.assertLessEqual(tam, CHUNK_BYTES, f"parte supera el limite: {tam}")
            self.assertEqual(page_errors, [])

            full_path = self.tmp / "benchmark_results" / "tesseract_full.csv"
            self.assertTrue(full_path.exists(), "no se generó tesseract_full.csv")
            _, full_rows = _leer_csv(full_path)
            self.assertEqual(len(full_rows), 3, f"filas en tesseract_full.csv: {full_rows}")
            self.assertEqual({r["imagen"] for r in full_rows}, set(NOMBRES))
        finally:
            context.close()


    def test_pdf_grande_se_filtra(self):
        context = self.browser.new_context(viewport={"width": 1280, "height": 900})
        context.add_init_script("window.OCR_CHUNK_BYTES = 16384;")
        page = context.new_page()
        page.set_default_timeout(20000)
        page_errors = []
        chunk_urls = []

        def _on_request(req):
            if "/upload-chunk" in req.url:
                chunk_urls.append(req.url)

        page.on("request", _on_request)
        page.on("pageerror", lambda err: page_errors.append(str(err)))
        try:
            page.goto(self.url, wait_until="load")
            page.wait_for_function(
                "() => !!document.querySelector('[x-data]')?._x_dataStack",
                timeout=15000,
            )

            if page.locator(".model-sel-btn").count() > 0:
                page.locator(".model-sel-btn").click()
                page.locator(".model-drop-item", has_text="Tesseract").click()
            engine = page.evaluate(
                "() => Alpine.$data(document.querySelector('[x-data]')).currentEngine"
            )
            self.assertEqual(engine, "tesseract")

            pdf_path = self.tmp / "documento_ficticio.pdf"
            pdf_path.write_bytes(b"%PDF-1.4\n" + b"x" * 30000 + b"\n%%EOF")
            img_paths = [self.tmp / "entrada_ficticia" / n for n in NOMBRES]
            page.set_input_files("#file-zip", [str(p) for p in img_paths] + [str(pdf_path)])

            expect(page.locator("#log .term-ok").filter(has_text=re.compile(r"Listo.*tesseract"))).to_be_visible(
                timeout=55000
            )
            expect(page.locator(".status-pill")).to_have_text("listo")

            log_text = page.locator("#log").inner_text()
            self.assertNotIn("error al subir", log_text)
            self.assertTrue(chunk_urls, "no se registraron POST a /upload-chunk")
            pdf_chunks = [u for u in chunk_urls if ".pdf" in u.lower()]
            self.assertEqual(pdf_chunks, [], f"POST a /upload-chunk con el pdf: {pdf_chunks}")
            self.assertEqual(page_errors, [])

            full_path = self.tmp / "benchmark_results" / "tesseract_full.csv"
            self.assertTrue(full_path.exists(), "no se generó tesseract_full.csv")
            _, full_rows = _leer_csv(full_path)
            self.assertEqual({r["imagen"] for r in full_rows}, set(NOMBRES))
        finally:
            context.close()


if __name__ == "__main__":
    unittest.main()
