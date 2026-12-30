import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from extractor_transferencias import extraer_datos


class TestRecorteTitular(unittest.TestCase):
    def test_recorte_cbu_titular_antes_de_cuit(self):
        texto = (
            "o Ficticia Carla Beatriz\n"
            "\\ \u2014 CUIT: 27-12345678-0\n"
            "Santander\n"
            "@®  $/USD - CBU 0720000000000000000001"
        )
        datos = extraer_datos(texto)
        self.assertEqual(datos["banco"], "Santander")
        self.assertEqual(datos["CBU"], "0720000000000000000001")
        self.assertEqual(datos["CUIT"], "27-12345678-0")
        self.assertEqual(datos["tipo_cuenta"], "CBU")
        self.assertEqual(datos["titular"], "Ficticia Carla Beatriz")

    def test_recorte_cvu_con_alias_cortado(self):
        texto = (
            "_o , Rosa Prueba Inventada\n"
            "“’ \" CUIT: 27-87654321-0\n"
            "Mercado Pago\n"
            "| SS | $ - CVU 0000003100000000000001\n"
            "Ali-- -- --- -"
        )
        datos = extraer_datos(texto)
        self.assertEqual(datos["banco"], "Mercado Pago")
        self.assertEqual(datos["CBU"], "N/A")
        self.assertEqual(datos["CUIT"], "27-87654321-0")
        self.assertEqual(datos["tipo_cuenta"], "CVU")
        self.assertEqual(datos["titular"], "Rosa Prueba Inventada")

    def test_apellido_que_coincide_con_un_banco(self):
        texto = (
            "Juan Santander Ficticio\n"
            "CUIT: 20-00000000-0\n"
            "Galicia\n"
            "CBU 0070000000000000000001"
        )
        datos = extraer_datos(texto)
        self.assertEqual(datos["banco"], "Galicia")
        self.assertEqual(datos["CBU"], "0070000000000000000001")
        self.assertEqual(datos["CUIT"], "20-00000000-0")
        self.assertEqual(datos["tipo_cuenta"], "CBU")
        self.assertEqual(datos["titular"], "Juan Santander Ficticio")

    def test_linea_previa_banco_o_texto_de_app_no_es_titular(self):
        casos = [
            (
                "Mercado Pago\n"
                "CUIT: 20-00000000-1\n"
                "Galicia\n"
                "CBU 0070000000000000000001"
            ),
            (
                "Nueva Transferencia\n"
                "CUIT: 20-00000000-2\n"
                "Galicia\n"
                "CBU 0070000000000000000001"
            ),
        ]
        for texto in casos:
            with self.subTest(linea=texto.splitlines()[0]):
                datos = extraer_datos(texto)
                self.assertEqual(datos["titular"], "")

    def test_linea_previa_terminada_en_signo_de_interrogacion_no_es_titular(self):
        texto = (
            "BEATRIZ,FICTICIA?\n"
            "CUIT: 20-00000000-3\n"
            "Galicia\n"
            "CBU 0070000000000000000001"
        )
        datos = extraer_datos(texto)
        self.assertEqual(datos["titular"], "")

    def test_sin_cuit_legible_no_falla(self):
        casos = [
            "Ficticia Carla Beatriz\nSantander\nCBU 0720000000000000000001",
            "Ficticia Carla Beatriz\nCUIT: 27-1234567\nSantander\nCBU 0720000000000000000001",
        ]
        for texto in casos:
            with self.subTest(texto=texto):
                datos = extraer_datos(texto)
                self.assertEqual(datos["CUIT"], "")

    def test_etiquetas_cuit_tolerantes_con_ruido_ocr(self):
        casos = [
            ("UIT", "27-12345678-5"),
            ("Curt", "20-00000000-4"),
            ("Cult", "23-11111111-2"),
        ]
        for etiqueta, cuit in casos:
            texto = (
                "Ficticia Carla Beatriz\n"
                f"o {etiqueta}: {cuit}\n"
                "Santander\n"
                "CBU 0720000000000000000001"
            )
            with self.subTest(etiqueta=etiqueta):
                datos = extraer_datos(texto)
                self.assertEqual(datos["CUIT"], cuit)
                self.assertEqual(datos["titular"], "Ficticia Carla Beatriz")
                self.assertEqual(datos["CBU"], "0720000000000000000001")

    def test_etiqueta_tolerante_exige_numero_completo(self):
        for etiqueta in ("UIT", "Curt", "Cult", "CUI"):
            for numero in ("27-12345678", "27-1234567-0", "2712345678-0"):
                texto = (
                    "Ficticia Carla Beatriz\n"
                    f"{etiqueta}: {numero}\n"
                    "Santander\n"
                    "CBU 0720000000000000000001"
                )
                with self.subTest(etiqueta=etiqueta, numero=numero):
                    datos = extraer_datos(texto)
                    self.assertEqual(datos["CUIT"], "")

    def test_nombre_con_palabra_corrupta_no_guarda_parcial(self):
        texto = (
            "o 1Ficticia Carla Beatriz\n"
            "CUIT: 27-12345678-0\n"
            "Santander\n"
            "CBU 0720000000000000000001"
        )
        datos = extraer_datos(texto)
        self.assertEqual(datos["titular"], "")
        self.assertEqual(datos["CUIT"], "27-12345678-0")


if __name__ == "__main__":
    unittest.main()
