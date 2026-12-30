import csv
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import expect, sync_playwright

REPO = Path(__file__).resolve().parent.parent
FONT_REGULAR = r"C:\Windows\Fonts\arial.ttf"
FONT_BOLD = r"C:\Windows\Fonts\arialbd.ttf"

IMG_A = "a_transferencia_ficticia.png"
IMG_B = "b_cbu_ficticio.png"
IMG_C = "c_cvu_ficticio.png"
IMG_D = "d_foto_ficticia.png"


def _font(size, bold=False):
    path = FONT_BOLD if bold else FONT_REGULAR
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default()


def _centered(draw, width, y, text, font, fill):
    box = draw.textbbox((0, 0), text, font=font)
    draw.text(((width - (box[2] - box[0])) // 2 - box[0], y), text, font=font, fill=fill)


def _generar_imagenes(destino: Path):
    destino.mkdir(parents=True, exist_ok=True)

    img = Image.new("RGB", (720, 1600), "white")
    d = ImageDraw.Draw(img)
    _centered(d, 720, 260, "¿Le querés transferir a", _font(40), (90, 90, 90))
    _centered(d, 720, 380, "CARLA", _font(72, True), (20, 20, 20))
    _centered(d, 720, 490, "BEATRIZ,FICTICIA?", _font(72, True), (20, 20, 20))
    d.text((60, 760), "CUIT: 27 - 34567890 - 0", font=_font(42), fill=(20, 20, 20))
    d.text((60, 880), "Banco        Provincia BA", font=_font(40), fill=(20, 20, 20))
    d.text((60, 990), "Alias        PRUEBA.TEST", font=_font(40), fill=(20, 20, 20))
    d.text((60, 1100), "CBU        0140000712345678901233", font=_font(40), fill=(20, 20, 20))
    img.save(destino / IMG_A)

    img = Image.new("RGB", (1080, 320), "white")
    d = ImageDraw.Draw(img)
    d.text((60, 55), "Ficticia Carla Beatriz", font=_font(64, True), fill=(20, 20, 20))
    d.text((60, 145), "CUIT: 27-41827364-5", font=_font(38), fill=(120, 120, 120))
    d.text((60, 220), "Santander", font=_font(44, True), fill=(200, 30, 30))
    d.text((60, 275), "$/USD · CBU 0720000798765432109877", font=_font(34), fill=(40, 40, 40))
    img.save(destino / IMG_B)

    img = Image.new("RGB", (1080, 360), "white")
    d = ImageDraw.Draw(img)
    d.text((60, 45), "Rosa Prueba Inventada", font=_font(62, True), fill=(20, 20, 20))
    d.text((60, 130), "CUIT: 27-59283746-9", font=_font(38), fill=(120, 120, 120))
    d.text((60, 195), "Mercado Pago", font=_font(44, True), fill=(0, 120, 200))
    d.text((60, 250), "$ · CVU 0000013098765432109877", font=_font(34), fill=(40, 40, 40))
    d.text(
        (60, 310),
        "alias.ficticio.cortado.por.borde.derecho.0123456789",
        font=_font(38),
        fill=(60, 60, 60),
    )
    img.save(destino / IMG_C)

    img = Image.new("RGB", (1200, 480), (228, 228, 228))
    d = ImageDraw.Draw(img)
    d.ellipse((60, 120, 300, 360), fill=(30, 90, 200))
    iniciales = _font(96, True)
    box = d.textbbox((0, 0), "AF", font=iniciales)
    d.text(
        (180 - (box[2] - box[0]) // 2 - box[0], 240 - (box[3] - box[1]) // 2 - box[1]),
        "AF",
        font=iniciales,
        fill=(255, 255, 255),
    )
    d.text((360, 70), "APELLIDO FICTICIO", font=_font(56, True), fill=(20, 20, 20))
    d.text((360, 170), "BANCO DE LA NACION ARGENTINA", font=_font(34, True), fill=(20, 20, 20))
    d.text((360, 250), "CUIT: 27 - 83746502 - 3", font=_font(36), fill=(60, 60, 60))
    d.text((360, 330), "CBU/CVU 0110000645678901234564", font=_font(36), fill=(40, 40, 40))
    img.save(destino / IMG_D)

    return [destino / IMG_A, destino / IMG_B, destino / IMG_C, destino / IMG_D]


def _puerto_libre():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _leer_csv(path: Path):
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        return list(reader.fieldnames or []), list(reader)


@unittest.skipUnless(
    Path(FONT_REGULAR).exists() and Path(FONT_BOLD).exists(),
    "Se requieren fuentes Arial de Windows",
)
class TestWebFormatos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="ocr_e2e_"))
        for py in REPO.glob("*.py"):
            shutil.copy2(py, cls.tmp / py.name)
        shutil.copytree(REPO / "templates", cls.tmp / "templates")
        cls.imagenes = _generar_imagenes(cls.tmp / "imagenes_ficticias")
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

    def test_formatos_por_interfaz_web(self):
        context = self.browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        page.set_default_timeout(20000)
        page_errors = []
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
            fc.value.set_files([str(p) for p in self.imagenes])

            expect(page.locator("#log .term-ok").filter(has_text=re.compile(r"Listo.*tesseract"))).to_be_visible(
                timeout=55000
            )
            expect(page.locator(".status-pill")).to_have_text("listo")

            full_path = self.tmp / "benchmark_results" / "tesseract_full.csv"
            final_path = self.tmp / "benchmark_results" / "tesseract.csv"
            self.assertTrue(full_path.exists(), "no se generó tesseract_full.csv")
            self.assertTrue(final_path.exists(), "no se generó tesseract.csv")

            _, full_rows = _leer_csv(full_path)
            self.assertEqual(len(full_rows), 4, f"filas en tesseract_full.csv: {full_rows}")
            por_imagen = {r["imagen"]: r for r in full_rows}
            self.assertEqual(set(por_imagen), {IMG_A, IMG_B, IMG_C, IMG_D})

            esperado = {
                IMG_A: {
                    "titular": "Carla Beatriz Ficticia",
                    "banco": {"Provincia", "Provincia BA"},
                    "CBU": "0140000712345678901233",
                    "CUIT": "27-34567890-0",
                },
                IMG_B: {
                    "titular": "Ficticia Carla Beatriz",
                    "banco": "Santander",
                    "CBU": "0720000798765432109877",
                    "CUIT": "27-41827364-5",
                },
                IMG_C: {
                    "titular": "Rosa Prueba Inventada",
                    "banco": "Mercado Pago",
                    "CBU": "N/A",
                    "CUIT": "27-59283746-9",
                },
                IMG_D: {
                    "titular": "Apellido Ficticio",
                    "banco": "Nación",
                    "CBU": "0110000645678901234564",
                    "CUIT": "27-83746502-3",
                },
            }
            for nombre, campos in esperado.items():
                fila = por_imagen[nombre]
                for campo, valor in campos.items():
                    with self.subTest(imagen=nombre, campo=campo):
                        actual = (fila.get(campo) or "").strip()
                        if isinstance(valor, set):
                            self.assertIn(actual, valor)
                        else:
                            self.assertEqual(actual, valor)

            fieldnames, final_rows = _leer_csv(final_path)
            self.assertEqual(fieldnames, ["CBU", "CUIT", "titular", "banco"])
            self.assertEqual(len(final_rows), 3, f"filas en tesseract.csv: {final_rows}")
            cbus = {(r.get("CBU") or "").strip() for r in final_rows}
            self.assertEqual(
                cbus,
                {
                    "0140000712345678901233",
                    "0720000798765432109877",
                    "0110000645678901234564",
                },
            )
            self.assertNotIn("N/A", cbus)
        finally:
            context.close()


if __name__ == "__main__":
    unittest.main()
