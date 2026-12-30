import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import extractor_transferencias as extractor


TEXTO_BASE = (
    "iLe querés transferir a\n"
    "CARLA\n"
    "BEATRIZ,FICTICIA?\n"
    "CUIT: 27 - 12345678 - 0\n"
    "Si el nombre no es el que esperabas, no sigas.\n"
    "Banco G Provincia BA\n"
    "Alias PRUEBA.TEST\n"
    "CBU 0140000000000000000001\n"
    "No es a quien busco"
)


def _lineas(texto):
    return [l.strip() for l in texto.splitlines() if l.strip()]


class TestFormatoPregunta(unittest.TestCase):
    def _titular_por_pregunta(self, lineas):
        fn = getattr(extractor, "_titular_por_pregunta", None)
        if fn is None:
            self.fail("titular: falta _titular_por_pregunta")
        return fn(lineas)

    def test_caso_1_todos_los_campos(self):
        datos = extractor.extraer_datos(TEXTO_BASE)
        self.assertEqual(datos["banco"], "Provincia")
        self.assertEqual(datos["CBU"], "0140000000000000000001")
        self.assertEqual(datos["CUIT"], "27-12345678-0")
        self.assertEqual(datos["tipo_cuenta"], "CBU")
        self.assertEqual(datos["titular"], "Carla Beatriz Ficticia")

    def test_caso_2_nombre_misma_linea_de_la_pregunta(self):
        texto = (
            "¿Le querés transferir a CARLA BEATRIZ FICTICIA?\n"
            "CUIT: 27 - 12345678 - 0\n"
            "Banco G Provincia BA\n"
            "CBU 0140000000000000000001\n"
            "No es a quien busco"
        )
        self.assertEqual(
            self._titular_por_pregunta(_lineas(texto)),
            "Carla Beatriz Ficticia",
        )

    def test_caso_2_nombre_en_tres_lineas(self):
        texto = (
            "¿Le querés transferir a\n"
            "CARLA\n"
            "BEATRIZ\n"
            "FICTICIA?\n"
            "CUIT: 27 - 12345678 - 0\n"
            "Banco G Provincia BA\n"
            "CBU 0140000000000000000001\n"
            "No es a quien busco"
        )
        self.assertEqual(
            self._titular_por_pregunta(_lineas(texto)),
            "Carla Beatriz Ficticia",
        )

    def test_caso_3_cuit_sin_primer_guion_no_se_inventa(self):
        texto = TEXTO_BASE.replace("CUIT: 27 - 12345678 - 0", "CUIT: 2712345678-0")
        datos = extractor.extraer_datos(texto)
        self.assertEqual(datos["CUIT"], "")

    def test_caso_4_sin_pregunta_no_guarda_nombre_parcial(self):
        texto = (
            "BEATRIZ,FICTICIA?\n"
            "CUIT: 27 - 12345678 - 0\n"
            "Banco G Provincia BA\n"
            "Alias PRUEBA.TEST\n"
            "CBU 0140000000000000000001\n"
            "No es a quien busco"
        )
        self.assertEqual(self._titular_por_pregunta(_lineas(texto)), "")
        self.assertEqual(extractor.extraer_datos(texto)["titular"], "")

    def test_caso_5_cvu(self):
        texto = TEXTO_BASE.replace(
            "CBU 0140000000000000000001",
            "CVU 0000003100000000000001",
        )
        datos = extractor.extraer_datos(texto)
        self.assertEqual(datos["CBU"], "N/A")
        self.assertEqual(datos["tipo_cuenta"], "CVU")

    def test_caso_6_banco_cvu_con_aviso_no_inventa(self):
        texto = (
            "¿Le querés transferir a\n"
            "CARLA BEATRIZ FICTICIA?\n"
            "CUIT: 27 - 12345678 - 0\n"
            "No está en tus contactos\n"
            "Si el nombre no es el que esperabas, no sigas.\n"
            "Banco CVU\n"
            "Alias PRUEBA.TEST\n"
            "CVU " + "0000999" + "0" * 14 + "1\n"
            "No es a quien busco"
        )
        self.assertEqual(extractor.extraer_datos(texto)["banco"], "")

    def test_caso_7_alias_macro_no_es_banco(self):
        texto = (
            "¿Le querés transferir a\n"
            "CARLA BEATRIZ FICTICIA?\n"
            "CUIT: 27 - 12345678 - 0\n"
            "Banco CVU\n"
            "Alias MACRO.TEST\n"
            "CVU " + "0000999" + "0" * 14 + "1\n"
            "No es a quien busco"
        )
        self.assertEqual(extractor.extraer_datos(texto)["banco"], "")

    def test_caso_8_recorte_sin_pregunta_con_aviso_no_infiere(self):
        texto = (
            "CARLA BEATRIZ FICTICIA\n"
            "CUIT: 27 - 12345678 - 0\n"
            "Si el nombre no es el que esperabas, no sigas.\n"
        )
        datos = extractor.extraer_datos(texto)
        self.assertEqual(datos["banco"], "")
        self.assertEqual(datos["titular"], "")


if __name__ == "__main__":
    unittest.main()
