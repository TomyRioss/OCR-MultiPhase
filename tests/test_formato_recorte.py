import csv
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bancos_cbu import cbu_valido, cuit_valido
from extractor_transferencias import extraer_datos
import repair


def _cbu(base20):
    base20 = str(base20)
    p7 = [int(x) for x in base20[:7]]
    p13 = [int(x) for x in base20[7:20].ljust(13, "0")]
    dv1 = (10 - sum(a * b for a, b in zip(p7, (7, 1, 3, 9, 7, 1, 3))) % 10) % 10
    dv2 = (10 - sum(a * b for a, b in zip(p13, (3, 9, 7, 1, 3, 9, 7, 1, 3, 9, 7, 1, 3))) % 10) % 10
    return "".join(map(str, p7)) + str(dv1) + "".join(map(str, p13)) + str(dv2)


def _cuit(base10):
    d = [int(x) for x in base10]
    v = 11 - sum(a * b for a, b in zip(d, (5, 4, 3, 2, 7, 6, 5, 4, 3, 2))) % 11
    if v == 11:
        v = 0
    return f"{base10[:2]}-{base10[2:10]}-{v}"


def _crear_csv(tmp, fila, tamano=(600, 100), color=(255, 255, 255)):
    Image.new("RGB", tamano, color).save(tmp / "imagen.png")
    csv_path = tmp / "datos.csv"
    campos = ["imagen", "CBU", "CUIT", "titular", "banco"]
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=campos)
        writer.writeheader()
        writer.writerow(fila)
    return csv_path


def _leer_fila(csv_path):
    with open(csv_path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))[0]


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


class TestRecorteAmpliado(unittest.TestCase):
    def test_etiqueta_generica_cbu_cvu_y_vacio(self):
        numero = _cbu("07200000000000010000")
        for etiqueta in ("CBU/CVU", "CVU/CBU", "CBU / CVU", "C&U/CVU", "cbu/cvu"):
            with self.subTest(etiqueta=etiqueta):
                texto = (
                    "FICTICIO RECORTE UNO\n"
                    "CUIT: 27-12345678-0\n"
                    "Santander\n"
                    f"{etiqueta} {numero}\n"
                )
                datos = extraer_datos(texto)
                self.assertEqual(datos["CBU"], numero)
                self.assertEqual(datos["tipo_cuenta"], "CBU")
        datos_vacio = extraer_datos(
            "FICTICIO RECORTE UNO\nCUIT: 27-12345678-0\nSantander\nCBU/CVU\n"
        )
        self.assertEqual(datos_vacio["CBU"], "")
        self.assertEqual(datos_vacio["tipo_cuenta"], "CBU")

    def test_cbu_partido_solo_si_valido_y_misma_linea(self):
        numero = _cbu("07200000000000010000")
        datos = extraer_datos(
            "FICTICIO RECORTE DOS\nCUIT: 27-12345678-0\nSantander\n"
            f"CBU/CVU {numero[:16]} {numero[16:]}\n"
        )
        self.assertEqual(datos["CBU"], numero)

        invalido = numero[:-1] + ("0" if numero[-1] != "0" else "1")
        datos_invalido = extraer_datos(
            "FICTICIO RECORTE DOS\nCUIT: 27-12345678-0\nSantander\n"
            f"CBU/CVU {invalido[:16]} {invalido[16:]}\n"
        )
        self.assertEqual(datos_invalido["CBU"], "")

        datos_otra_linea = extraer_datos(
            "FICTICIO RECORTE DOS\nCUIT: 27-12345678-0\nSantander\n"
            f"CBU/CVU {numero[:16]}\n"
            f"ALIAS {numero[16:]}\n"
        )
        self.assertEqual(datos_otra_linea["CBU"], "")

    def test_foto_con_banco_entre_nombre_y_cuit_no_toma_banco(self):
        numero = _cbu("01403686036609510000")
        texto = (
            "FICTICIO RECORTE TRES\n"
            "BANCO DE LA PROVINCIA DE BUENOS\n"
            "AIRES\n"
            "S.A.\n"
            "CUIT 27-12345678-0\n"
            f"CBU/CVU {numero}\n"
        )
        datos = extraer_datos(texto)
        self.assertEqual(datos["titular"], "Ficticio Recorte Tres")
        self.assertEqual(datos["banco"], "Provincia")

    def test_ruido_de_icono_y_dos_renglones_en_recorte(self):
        numero = _cbu("07200000000000010000")
        casos = [
            ("o __Ficticio Uno", "Ficticio Uno"),
            ("co _Ficticio Dos", "Ficticio Dos"),
            ("o ._-_Ficticio Tres", "Ficticio Tres"),
        ]
        for linea, esperado in casos:
            with self.subTest(linea=linea):
                texto = (
                    f"{linea}\n"
                    "CUIT: 27-12345678-0\n"
                    "Santander\n"
                    f"CBU {numero}\n"
                )
                self.assertEqual(extraer_datos(texto)["titular"], esperado)

        texto_dos_renglones = (
            "Ficticio Perez Juan\n"
            "2 Sebastian\n"
            "CUIT: 27-12345678-0\n"
            "Santander\n"
            f"CBU {numero}\n"
        )
        self.assertEqual(
            extraer_datos(texto_dos_renglones)["titular"],
            "Ficticio Perez Juan Sebastian",
        )

        texto_pegado = "o \u2014sCFicticio\nCUIT: 27-12345678-0\nSantander\nCBU/N/A\n"
        self.assertEqual(extraer_datos(texto_pegado)["titular"], "")

    def test_etiquetas_cuit_con_ruido_extra(self):
        numero = _cbu("07200000000000010000")
        for etiqueta in ("Cult", "CuIT", "CUT", "Cut", "QUIT"):
            with self.subTest(etiqueta=etiqueta):
                texto = (
                    "FICTICIO RECORTE CUATRO\n"
                    f"{etiqueta}: 27-12345678-0\n"
                    "Santander\n"
                    f"CBU {numero}\n"
                )
                datos = extraer_datos(texto)
                self.assertEqual(datos["CUIT"], "27-12345678-0")
                self.assertEqual(datos["titular"], "Ficticio Recorte Cuatro")

    def test_validadores_y_cuit_invalido_no_reemplaza_por_invalido(self):
        cbu = _cbu("07200000000000010000")
        cuit = _cuit("2712345678")
        self.assertTrue(cbu_valido(cbu))
        self.assertTrue(cuit_valido(cuit))
        invalido_cbu = cbu[:-1] + ("0" if cbu[-1] != "0" else "1")
        invalido_cuit = cuit[:-1] + ("0" if cuit[-1] != "0" else "1")
        self.assertFalse(cbu_valido(invalido_cbu))
        self.assertFalse(cuit_valido(invalido_cuit))

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            fila = {
                "imagen": "imagen.png", "CBU": cbu, "CUIT": invalido_cuit,
                "titular": "Ficticio Prueba", "banco": "Santander",
            }
            csv_path = _crear_csv(tmp, fila)
            texto = (
                "FICTICIO PRUEBA\n"
                f"{invalido_cuit}\n"
                "Santander\n"
                f"CBU {cbu}\n"
            )
            with mock.patch.object(repair, "ocr_tesseract_pil", return_value=texto):
                repair.reparar_csv(csv_path, tmp)
            self.assertEqual(_leer_fila(csv_path)["CUIT"], invalido_cuit)

    def test_recorte_apaisado_relee_sin_franja_para_titular(self):
        cuit = _cuit("2712345678")
        cbu = _cbu("07200000000000010000")
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            fila = {
                "imagen": "imagen.png", "CBU": cbu, "CUIT": cuit,
                "titular": "", "banco": "Santander",
            }
            csv_path = _crear_csv(tmp, fila, tamano=(800, 120), color=(255, 255, 255))
            anchos = []

            def fake_ocr(img):
                anchos.append(img.width)
                if img.width < 790:
                    nombre = "FICTICIO RECORTE LIMPIO"
                else:
                    nombre = "o \u2014sCFicticio"
                return (
                    f"{nombre}\n"
                    f"CUIT: {cuit}\n"
                    "Santander\n"
                    f"CBU {cbu}\n"
                )

            with mock.patch.object(repair, "ocr_tesseract_pil", side_effect=fake_ocr):
                repair.reparar_csv(csv_path, tmp)
            self.assertEqual(_leer_fila(csv_path)["titular"], "Ficticio Recorte Limpio")
            self.assertTrue(any(a < 790 for a in anchos))


class TestRecorteCasosFicticios(unittest.TestCase):
    def _titular(self, nombre, cbu="07200000000000010000"):
        numero = _cbu(cbu)
        texto = (
            f"{nombre}\n"
            "CUIT: 27-12345678-0\n"
            "Santander\n"
            f"CBU {numero}\n"
        )
        return extraer_datos(texto)["titular"]

    def test_particulas_y_nombres_cortos_en_recorte(self):
        casos = [
            ("DE LUNA MARIANA", "De Luna Mariana"),
            ("DA ROSA PAOLA", "Da Rosa Paola"),
            ("MARIA DE LOS ANGELES", "Maria De Los Angeles"),
            ("ANA PAZ", "Ana Paz"),
            ("LUZ MARIA FICTICIA", "Luz Maria Ficticia"),
        ]
        for crudo, esperado in casos:
            with self.subTest(crudo=crudo):
                self.assertEqual(self._titular(crudo), esperado)

    def test_continuacion_de_banco_en_recorte(self):
        numero = _cbu("07200000000000010000")
        casos = [
            ("NUEVO BANCO DE SANTA FE SOCIEDAD", "ANONIMA"),
            ("INDUSTRIAL AND COMMERCIAL BANK OF", "CHINA"),
        ]
        for banco_uno, banco_dos in casos:
            with self.subTest(banco=banco_uno):
                texto = (
                    "FICTICIO RECORTE CINCO\n"
                    f"{banco_uno}\n"
                    f"{banco_dos}\n"
                    "CUIT: 27-12345678-0\n"
                    f"CBU {numero}\n"
                )
                self.assertEqual(extraer_datos(texto)["titular"], "Ficticio Recorte Cinco")

    def test_coma_sin_espacio_en_recorte(self):
        self.assertEqual(self._titular("FICTICIO UNO,FICTICIO DOS"), "Ficticio Uno Ficticio Dos")

    def test_ruido_corto_al_inicio_y_al_final_en_recorte(self):
        casos = [
            ("AFP MARTIN FICTICIA", "Martin Ficticia"),
            ("FICTICIA APOLINARIA Eg", "Ficticia Apolinaria"),
            ("Ficticio Apolinaria eG", "Ficticio Apolinaria"),
        ]
        for crudo, esperado in casos:
            with self.subTest(crudo=crudo):
                self.assertEqual(self._titular(crudo), esperado)

    def test_titular_solo_palabras_muy_cortas_se_descarta_en_recorte(self):
        for crudo in ("COS RT EA EE AS", "Cos Rt Ea Ee As"):
            with self.subTest(crudo=crudo):
                self.assertEqual(self._titular(crudo), "")
        self.assertEqual(self._titular("LI WEI"), "Li Wei")
        self.assertEqual(self._titular("ANA PAZ"), "Ana Paz")

    def test_etiqueta_titular_en_misma_linea_en_recorte(self):
        numero = _cbu("07200000000000010000")
        texto = (
            "Titular Ficticio Juan Carlos\n"
            "CUIT: 27-12345678-0\n"
            "Santander\n"
            f"CBU {numero}\n"
        )
        self.assertEqual(extraer_datos(texto)["titular"], "Ficticio Juan Carlos")
        texto_corto = (
            "Titular Ficticio\n"
            "CUIT: 27-12345678-0\n"
            "Santander\n"
            f"CBU {numero}\n"
        )
        self.assertEqual(extraer_datos(texto_corto)["titular"], "")


if __name__ == "__main__":
    unittest.main()
