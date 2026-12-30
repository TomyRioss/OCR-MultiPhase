import io
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app as app_mod
from check import analizar_csv


CSV_TEXTO = (
    "titular,banco,CBU,CUIT,imagen\n"
    "TITULAR UNO,Banco Demo,0140000000000000000001,20-12345678-3,img1.png\n"
    "TITULAR DOS,Banco Demo,,20-12345678-4,img2.png\n"
    "TITULAR TRES,Banco Demo,N/A,20-12345678-5,img3.png\n"
)


class TestCheckBom(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()
        super().tearDown()

    def _escribir(self, nombre, contenido, encoding):
        ruta = self.base / nombre
        ruta.write_bytes(contenido.encode(encoding))
        return ruta

    def test_mismo_resultado_con_y_sin_bom(self):
        sin_bom = self._escribir("sin_bom.csv", CSV_TEXTO, "utf-8")
        con_bom = self._escribir("con_bom.csv", CSV_TEXTO, "utf-8-sig")

        r_sin = analizar_csv(sin_bom)
        r_con = analizar_csv(con_bom)

        self.assertEqual(r_con["total"], r_sin["total"])
        self.assertEqual(r_con["total"], 3)
        self.assertEqual(r_con["campos"], r_sin["campos"])
        self.assertEqual(r_con["incompletas"], r_sin["incompletas"])
        self.assertEqual(
            r_con["campos"]["CBU"],
            {"vacios": 1, "na": 1, "ok": 1},
        )
        self.assertEqual(r_con["incompletas"], [{"imagen": "img2.png", "faltantes": ["CBU"]}])
        self.assertIn("CBU", r_con["campos"])
        self.assertNotIn("\ufeffCBU", r_con["campos"])

    def test_web_check_csv_con_bom_devuelve_cbus_en_ok(self):
        client = app_mod.app.test_client()
        datos = {
            "file": (io.BytesIO(CSV_TEXTO.encode("utf-8-sig")), "con_bom.csv"),
        }
        resp = client.post("/check-csv", data=datos, content_type="multipart/form-data")
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["campos"]["CBU"]["ok"], 1)
        self.assertEqual(body["campos"]["CBU"]["vacios"], 1)
        self.assertEqual(body["campos"]["CBU"]["na"], 1)
        self.assertEqual(body["total"], 3)


if __name__ == "__main__":
    unittest.main()
