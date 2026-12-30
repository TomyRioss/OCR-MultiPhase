import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app as app_mod


CSV_TEXTO = (
    "CBU,CUIT,titular,banco,imagen\n"
    "0140000000000000000001,20-12345678-3,TITULAR UNO,Banco Demo,uno.png\n"
)


class TestDescargaCsv(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.out = Path(self._tmp.name)
        (self.out / "tesseract.csv").write_bytes(CSV_TEXTO.encode("utf-8"))
        self._patch = mock.patch.object(app_mod, "OUT_DIR", self.out)
        self._patch.start()
        self.client = app_mod.app.test_client()

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()
        super().tearDown()

    def test_csv_bytes_identicos_y_cbu_con_ceros(self):
        resp = self.client.get("/csv/tesseract?formato=csv")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.mimetype, "text/csv")
        self.assertEqual(resp.data, CSV_TEXTO.encode("utf-8"))
        self.assertIn(b"0140000000000000000001", resp.data)
        disp = resp.headers.get("Content-Disposition", "")
        self.assertIn("attachment", disp)
        self.assertIn("tesseract.csv", disp)
        resp.close()

    def test_csv_nombre_con_fecha(self):
        resp = self.client.get("/csv/tesseract?formato=csv&fecha=2026-06-28%2020:26:00")
        self.assertEqual(resp.status_code, 200)
        disp = resp.headers.get("Content-Disposition", "")
        self.assertIn("Extraccion 28-6 20:26.csv", disp)
        resp.close()

    def test_excel_sin_cambios_y_cbu_texto(self):
        for url in ("/csv/tesseract", "/csv/tesseract?formato=xlsx"):
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(
                    resp.mimetype,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
                self.assertIn("tesseract.xlsx", resp.headers.get("Content-Disposition", ""))
                wb = load_workbook(io.BytesIO(resp.data))
                ws = wb.active
                self.assertEqual(ws.cell(row=2, column=1).value, "0140000000000000000001")
                self.assertIsInstance(ws.cell(row=2, column=1).value, str)

    def test_excel_nombre_con_fecha(self):
        resp = self.client.get("/csv/tesseract?formato=xlsx&fecha=2026-06-28%2020:26:00")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(
            "Extraccion 28-6 20:26.xlsx",
            resp.headers.get("Content-Disposition", ""),
        )

    def test_formato_invalido_400(self):
        resp = self.client.get("/csv/tesseract?formato=pdf")
        self.assertEqual(resp.status_code, 400)

    def test_engine_inexistente_404(self):
        resp = self.client.get("/csv/noexiste?formato=csv")
        self.assertEqual(resp.status_code, 404)


if __name__ == "__main__":
    unittest.main()
