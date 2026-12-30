import csv
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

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


def _texto_cbu(linea_cbu, nombre="FICTICIO PRUEBA",
              banco="BANCO DE LA PROVINCIA DE BUENOS\nAIRES\nS.A.", cuit="27-12345678-0"):
    return f"{nombre}\n{banco}\nCUIT {cuit}\n{linea_cbu}\n"


def _crear_csv(tmp, fila, tamano=(600, 100), color=(170, 170, 170)):
    img_path = tmp / "imagen.png"
    Image.new("RGB", tamano, color).save(img_path)
    csv_path = tmp / "datos.csv"
    campos = ["imagen", "CBU", "CUIT", "titular", "banco"]
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=campos)
        writer.writeheader()
        writer.writerow(fila)
    return csv_path, img_path


def _leer_fila(csv_path):
    with open(csv_path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))[0]


class TestFotoCBU(unittest.TestCase):
    def test_etiqueta_generica_acepta_ambos_ordenes_y_ruido_ocr(self):
        numero = _cbu("01403686036609510000")
        for etiqueta in ("CBU/CVU", "CVU/CBU", "CBU / CVU", "C&U/CVU", "cbu/cvu", "cvu / cbu"):
            with self.subTest(etiqueta=etiqueta):
                datos = extraer_datos(_texto_cbu(f"{etiqueta} {numero}"))
                self.assertEqual(datos["CBU"], numero)
                self.assertEqual(datos["tipo_cuenta"], "CBU")

    def test_etiqueta_generica_sin_numero_deja_cbu_vacio(self):
        for etiqueta in ("CBU/CVU", "CVU/CBU", "C&U/CVU"):
            with self.subTest(etiqueta=etiqueta):
                datos = extraer_datos(_texto_cbu(etiqueta))
                self.assertEqual(datos["CBU"], "")
                self.assertEqual(datos["tipo_cuenta"], "CBU")

    def test_cbu_partido_en_espacios_se_une_solo_si_es_valido(self):
        numero = _cbu("01403686036609510000")
        datos = extraer_datos(_texto_cbu(f"CBU/CVU {numero[:16]} {numero[16:]}"))
        self.assertEqual(datos["CBU"], numero)
        self.assertEqual(datos["tipo_cuenta"], "CBU")

        invalido = numero[:-1] + ("0" if numero[-1] != "0" else "1")
        datos_invalidos = extraer_datos(_texto_cbu(f"CBU/CVU {invalido[:16]} {invalido[16:]}"))
        self.assertEqual(datos_invalidos["CBU"], "")
        self.assertEqual(datos_invalidos["tipo_cuenta"], "CBU")

    def test_no_une_digitos_de_otra_linea(self):
        numero = _cbu("01403686036609510000")
        texto = (
            "FICTICIO PRUEBA\n"
            "BANCO GALICIA\n"
            "CUIT 27-12345678-0\n"
            f"CBU/CVU {numero[:16]}\n"
            f"AIRES {numero[16:]}\n"
        )
        datos = extraer_datos(texto)
        self.assertEqual(datos["CBU"], "")

    def test_validadores_cbu_y_cuit(self):
        cbu = _cbu("01403686036609510000")
        self.assertTrue(cbu_valido(cbu))
        self.assertFalse(cbu_valido(cbu[:-1] + ("0" if cbu[-1] != "0" else "1")))
        self.assertFalse(cbu_valido(cbu[:-1]))
        self.assertFalse(cbu_valido("N/A"))
        cuit = _cuit("2712345678")
        self.assertTrue(cuit_valido(cuit))
        self.assertFalse(cuit_valido(cuit[:-1] + ("0" if cuit[-1] != "0" else "1")))
        self.assertFalse(cuit_valido("27-12345678"))


class TestFotoTitular(unittest.TestCase):
    def test_titular_foto_salta_banco_de_dos_renglones(self):
        numero = _cbu("01403686036609510000")
        datos = extraer_datos(_texto_cbu(f"CBU/CVU {numero}", nombre="FICTICIO PRUEBA"))
        self.assertEqual(datos["titular"], "Ficticio Prueba")
        self.assertEqual(datos["banco"], "Provincia")

    def test_titular_foto_une_dos_renglones(self):
        numero = _cbu("00700000000000010000")
        texto = (
            "FICTICIO PEREZ, NOMBRE\n"
            "ARIEL\n"
            "BANCO DE LA NACION ARGENTINA\n"
            "CUIT 27-12345678-0\n"
            f"CBU/CVU {numero}\n"
        )
        self.assertEqual(extraer_datos(texto)["titular"], "Ficticio Perez Nombre Ariel")

    def test_titular_nunca_es_banco_ni_billetera(self):
        numero = _cbu("00700000000000010000")
        for banco in ("BANCO GALICIA", "BANCO DE LA NACION ARGENTINA", "MERCADO PAGO", "PAYMOVIL"):
            with self.subTest(banco=banco):
                texto = f"{banco}\nCUIT 27-12345678-0\nCBU/CVU {numero}\n"
                self.assertEqual(extraer_datos(texto)["titular"], "")

    def test_apellido_que_coincide_con_banco_o_provincia_se_conserva(self):
        numero = _cbu("00700000000000010000")
        for nombre in ("JUAN SANTANDER FICTICIO", "PROVINCIA FICTICIO"):
            with self.subTest(nombre=nombre):
                texto = (
                    f"{nombre}\n"
                    "BANCO GALICIA\n"
                    "CUIT 27-12345678-0\n"
                    f"CBU/CVU {numero}\n"
                )
                self.assertEqual(extraer_datos(texto)["titular"], nombre.title())

    def test_quita_ruido_de_iniciales_al_inicio(self):
        numero = _cbu("00700000000000010000")
        casos = [
            ("\u00a9 FICTICIO UNO", "Ficticio Uno"),
            ("\u00ae FICTICIO DOS", "Ficticio Dos"),
            ("Fa ] FICTICIO TRES", "Ficticio Tres"),
            ("| Ze ) FICTICIO CUATRO", "Ficticio Cuatro"),
            ("CAC) FICTICIO CINCO", "Ficticio Cinco"),
            ("Sy FICTICIO SEIS", "Ficticio Seis"),
        ]
        for nombre_ocr, esperado in casos:
            with self.subTest(nombre_ocr=nombre_ocr):
                texto = (
                    f"{nombre_ocr}\n"
                    "BANCO GALICIA\n"
                    "CUIT 27-12345678-0\n"
                    f"CBU/CVU {numero}\n"
                )
                self.assertEqual(extraer_datos(texto)["titular"], esperado)


class TestRepairApaisada(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cbu = _cbu("01403686036609510000")
        self.cuit = _cuit("2712345678")

    def tearDown(self):
        self._tmp.cleanup()
        super().tearDown()

    def test_repara_cbu_partido_en_variante_posterior(self):
        fila = {
            "imagen": "imagen.png", "CBU": "", "CUIT": self.cuit,
            "titular": "Ficticio Prueba", "banco": "Provincia",
        }
        csv_path, _ = _crear_csv(self.tmp, fila)
        textos = [
            _texto_cbu("CBU/CVU 1111111111111111 111111", cuit=self.cuit),
            _texto_cbu(f"CBU/CVU {self.cbu[:16]} {self.cbu[16:]}", cuit=self.cuit),
        ]
        with mock.patch.object(repair, "ocr_tesseract_pil", side_effect=textos):
            repair.reparar_csv(csv_path, self.tmp)
        self.assertEqual(_leer_fila(csv_path)["CBU"], self.cbu)

    def test_cbu_con_verificador_malo_queda_vacio_si_no_hay_valido(self):
        invalido = self.cbu[:-1] + ("0" if self.cbu[-1] != "0" else "1")
        fila = {
            "imagen": "imagen.png", "CBU": invalido, "CUIT": self.cuit,
            "titular": "Ficticio Prueba", "banco": "Provincia",
        }
        csv_path, _ = _crear_csv(self.tmp, fila)
        texto = _texto_cbu(f"CBU/CVU {invalido}", cuit=self.cuit)
        with mock.patch.object(repair, "ocr_tesseract_pil", return_value=texto):
            repair.reparar_csv(csv_path, self.tmp)
        self.assertEqual(_leer_fila(csv_path)["CBU"], "")

    def test_cbu_valido_que_empieza_con_cero_es_cvu_na(self):
        cvu = _cbu("00000031000000010000")
        self.assertTrue(cbu_valido(cvu))
        fila = {
            "imagen": "imagen.png", "CBU": "", "CUIT": self.cuit,
            "titular": "Ficticio Prueba", "banco": "Mercado Pago",
        }
        csv_path, _ = _crear_csv(self.tmp, fila)
        texto = _texto_cbu(f"CVU {cvu}", banco="MERCADO PAGO", cuit=self.cuit)
        with mock.patch.object(repair, "ocr_tesseract_pil", return_value=texto):
            repair.reparar_csv(csv_path, self.tmp)
        self.assertEqual(_leer_fila(csv_path)["CBU"], "N/A")

    def test_cbu_valido_se_conserva_ante_lectura_cvu_na(self):
        cvu = _cbu("00000031000000010000")
        fila = {
            "imagen": "imagen.png", "CBU": self.cbu, "CUIT": self.cuit,
            "titular": "", "banco": "Provincia",
        }
        csv_path, _ = _crear_csv(self.tmp, fila)
        texto = _texto_cbu(f"CVU {cvu}", nombre="", banco="MERCADO PAGO", cuit=self.cuit)
        with mock.patch.object(repair, "ocr_tesseract_pil", return_value=texto):
            repair.reparar_csv(csv_path, self.tmp)
        self.assertEqual(_leer_fila(csv_path)["CBU"], self.cbu)

    def test_titular_banco_sin_nombre_queda_vacio(self):
        fila = {
            "imagen": "imagen.png", "CBU": self.cbu, "CUIT": self.cuit,
            "titular": "Banco Galicia", "banco": "Galicia",
        }
        csv_path, _ = _crear_csv(self.tmp, fila)
        texto = (
            "BANCO GALICIA\n"
            f"CUIT {self.cuit}\n"
            f"CBU/CVU {self.cbu}\n"
        )
        with mock.patch.object(repair, "ocr_tesseract_pil", return_value=texto):
            repair.reparar_csv(csv_path, self.tmp)
        self.assertEqual(_leer_fila(csv_path)["titular"], "")

    def test_titular_sospechoso_sin_nombre_se_conserva(self):
        fila = {
            "imagen": "imagen.png", "CBU": self.cbu, "CUIT": self.cuit,
            "titular": "Ficticio Extraordinariamente", "banco": "Galicia",
        }
        csv_path, _ = _crear_csv(self.tmp, fila)
        texto = (
            "BANCO GALICIA\n"
            f"CUIT {self.cuit}\n"
            f"CBU/CVU {self.cbu}\n"
        )
        with mock.patch.object(repair, "ocr_tesseract_pil", return_value=texto):
            repair.reparar_csv(csv_path, self.tmp)
        self.assertEqual(_leer_fila(csv_path)["titular"], "Ficticio Extraordinariamente")

    def test_fila_na_no_reintenta_cbu(self):
        fila = {
            "imagen": "imagen.png", "CBU": "N/A", "CUIT": self.cuit,
            "titular": "", "banco": "Mercado Pago",
        }
        csv_path, _ = _crear_csv(self.tmp, fila, tamano=(600, 100), color=(255, 255, 255))
        texto = _texto_cbu(f"CBU/CVU {self.cbu}", nombre="Ficticio Prueba",
                           banco="MERCADO PAGO", cuit=self.cuit)
        with mock.patch.object(repair, "ocr_tesseract_pil", return_value=texto):
            repair.reparar_csv(csv_path, self.tmp)
        salida = _leer_fila(csv_path)
        self.assertEqual(salida["CBU"], "N/A")
        self.assertEqual(salida["titular"], "Ficticio Prueba")

    def test_cuit_invalido_se_reemplaza_solo_por_uno_valido(self):
        invalido = self.cuit[:-1] + ("0" if self.cuit[-1] != "0" else "1")
        fila = {
            "imagen": "imagen.png", "CBU": self.cbu, "CUIT": invalido,
            "titular": "Ficticio Prueba", "banco": "Provincia",
        }
        csv_path, _ = _crear_csv(self.tmp, fila)
        textos = [
            _texto_cbu(f"CBU/CVU {self.cbu}", cuit=invalido),
            _texto_cbu(f"CBU/CVU {self.cbu}", cuit=self.cuit),
        ]
        with mock.patch.object(repair, "ocr_tesseract_pil", side_effect=textos):
            repair.reparar_csv(csv_path, self.tmp)
        self.assertEqual(_leer_fila(csv_path)["CUIT"], self.cuit)

    def test_titular_por_mayoria_entre_variantes(self):
        fila = {
            "imagen": "imagen.png", "CBU": "", "CUIT": self.cuit,
            "titular": "", "banco": "Provincia",
        }
        csv_path, _ = _crear_csv(self.tmp, fila)
        textos = [
            _texto_cbu("CBU/CVU", nombre="FICTICIO ALFA UNO", cuit=self.cuit),
            _texto_cbu("CBU/CVU", nombre="FICTICIO ALFA UNO", cuit=self.cuit),
            _texto_cbu(f"CBU/CVU {self.cbu}", nombre="FICTICIO BETA DOS", cuit=self.cuit),
        ]
        with mock.patch.object(repair, "ocr_tesseract_pil", side_effect=textos):
            repair.reparar_csv(csv_path, self.tmp)
        self.assertEqual(_leer_fila(csv_path)["titular"], "Ficticio Alfa Uno")

    def test_recorte_relee_sin_franja_del_icono(self):
        fila = {
            "imagen": "imagen.png", "CBU": self.cbu, "CUIT": self.cuit,
            "titular": "", "banco": "Galicia",
        }
        csv_path, _ = _crear_csv(self.tmp, fila, tamano=(600, 100), color=(255, 255, 255))
        anchos = []

        def fake_ocr(img):
            anchos.append(img.width)
            if img.width < 590:
                return _texto_cbu(f"CBU/CVU {self.cbu}", nombre="FICTICIO LIMPIO DOS",
                                  banco="GALICIA", cuit=self.cuit)
            return _texto_cbu(f"CBU/CVU {self.cbu}", nombre="o \u2014sCFicticio",
                              banco="GALICIA", cuit=self.cuit)

        with mock.patch.object(repair, "ocr_tesseract_pil", side_effect=fake_ocr):
            repair.reparar_csv(csv_path, self.tmp)
        self.assertEqual(_leer_fila(csv_path)["titular"], "Ficticio Limpio Dos")
        self.assertTrue(any(a < 590 for a in anchos))

    def test_vertical_usa_comportamiento_actual_sin_variantes_apaisadas(self):
        fila = {
            "imagen": "imagen.png", "CBU": "", "CUIT": self.cuit,
            "titular": "Ficticio Prueba", "banco": "Galicia",
        }
        csv_path, _ = _crear_csv(self.tmp, fila, tamano=(100, 300))
        texto = _texto_cbu(f"CBU/CVU {self.cbu}", nombre="FICTICIO PRUEBA",
                           banco="GALICIA", cuit=self.cuit)
        with mock.patch.object(repair, "_ocr_con_motor", return_value=texto) as motor_mock, \
                mock.patch.object(repair, "ocr_tesseract_pil") as apaisada_mock:
            repair.reparar_csv(csv_path, self.tmp)
        self.assertEqual(_leer_fila(csv_path)["CBU"], self.cbu)
        motor_mock.assert_called_once()
        apaisada_mock.assert_not_called()


class TestFotoTitularFicticio(unittest.TestCase):
    def _titular(self, nombre, cbu="00700000000000010000"):
        numero = _cbu(cbu)
        texto = (
            f"{nombre}\n"
            "BANCO GALICIA\n"
            "CUIT 27-12345678-0\n"
            f"CBU/CVU {numero}\n"
        )
        return extraer_datos(texto)["titular"]

    def test_etiqueta_titular_en_la_misma_linea(self):
        numero = _cbu("00700000000000010000")
        texto = (
            "Titular Ficticio Juan Carlos\n"
            "BANCO GALICIA\n"
            "CUIT 27-12345678-0\n"
            f"CBU/CVU {numero}\n"
        )
        self.assertEqual(extraer_datos(texto)["titular"], "Ficticio Juan Carlos")

    def test_etiqueta_titular_en_la_misma_linea_con_menos_de_dos_palabras(self):
        numero = _cbu("00700000000000010000")
        texto = (
            "Titular Ficticio\n"
            "BANCO GALICIA\n"
            "CUIT 27-12345678-0\n"
            f"CBU/CVU {numero}\n"
        )
        self.assertEqual(extraer_datos(texto)["titular"], "")

    def test_etiqueta_titular_con_nombre_en_la_linea_siguiente(self):
        numero = _cbu("00700000000000010000")
        texto = (
            "Titular\n"
            "Ficticio Juan Carlos\n"
            "BANCO GALICIA\n"
            "CUIT 27-12345678-0\n"
            f"CBU/CVU {numero}\n"
        )
        self.assertEqual(extraer_datos(texto)["titular"], "Ficticio Juan Carlos")

    def test_ruido_corto_al_inicio_y_al_final(self):
        casos = [
            ("AFP MARTIN FICTICIA", "Martin Ficticia"),
            ("AFP Martin Ficticia", "Martin Ficticia"),
            ("FICTICIA APOLINARIA Eg", "Ficticia Apolinaria"),
            ("Ficticia Apolinaria eG", "Ficticia Apolinaria"),
            ("Ficticia Apolinaria Eg", "Ficticia Apolinaria Eg"),
            ("FICTICIO PEREZ Eg", "Ficticio Perez"),
        ]
        for crudo, esperado in casos:
            with self.subTest(crudo=crudo):
                self.assertEqual(self._titular(crudo), esperado)

    def test_particulas_y_nombres_cortos_se_conservan(self):
        casos = [
            ("DE LUNA MARIANA", "De Luna Mariana"),
            ("DA ROSA PAOLA", "Da Rosa Paola"),
            ("MARIA DE LOS ANGELES", "Maria De Los Angeles"),
            ("SAN MARTIN FICTICIO", "San Martin Ficticio"),
            ("LUZ MARIA FICTICIA", "Luz Maria Ficticia"),
            ("EVA MARIA LIS", "Eva Maria Lis"),
            ("ANA PAZ", "Ana Paz"),
            ("LI WEI", "Li Wei"),
            ("DE LUNA MARIANA MA", "De Luna Mariana Ma"),
        ]
        for crudo, esperado in casos:
            with self.subTest(crudo=crudo):
                self.assertEqual(self._titular(crudo), esperado)

    def test_titular_solo_palabras_muy_cortas_se_descarta(self):
        for crudo in ("COS RT EA EE AS", "Cos Rt Ea Ee As"):
            with self.subTest(crudo=crudo):
                self.assertEqual(self._titular(crudo), "")
        self.assertEqual(self._titular("ANA LUZ PAZ"), "Ana Luz Paz")
        self.assertEqual(self._titular("LI WEI"), "Li Wei")

    def test_continuacion_de_banco_en_dos_renglones(self):
        numero = _cbu("07200000000000010000")
        casos = [
            ("NUEVO BANCO DE SANTA FE SOCIEDAD", "ANONIMA"),
            ("INDUSTRIAL AND COMMERCIAL BANK OF", "CHINA"),
        ]
        for banco_uno, banco_dos in casos:
            with self.subTest(banco=banco_uno):
                texto = (
                    "FICTICIO ENTIDAD UNO\n"
                    f"{banco_uno}\n"
                    f"{banco_dos}\n"
                    "CUIT 27-12345678-0\n"
                    f"CBU/CVU {numero}\n"
                )
                self.assertEqual(extraer_datos(texto)["titular"], "Ficticio Entidad Uno")

    def test_coma_sin_espacio_en_el_nombre(self):
        self.assertEqual(self._titular("FICTICIO UNO,FICTICIO DOS"), "Ficticio Uno Ficticio Dos")
        self.assertEqual(self._titular("FICTICIO UNO,DOS"), "Ficticio Uno Dos")

    def test_apellidos_cortos_en_mayusculas_se_conservan(self):
        casos = [
            ("GIL JUAN CARLOS", "Gil Juan Carlos"),
            ("RIO MARIA LAURA", "Rio Maria Laura"),
            ("SOL MARIANA BELEN", "Sol Mariana Belen"),
            ("LI MARIA ANA", "Li Maria Ana"),
            ("FE MARIA SANTA", "Fe Maria Santa"),
            ("O CONNOR JUAN", "Connor Juan"),
            ("D ANGELO MARIA", "Angelo Maria"),
        ]
        for crudo, esperado in casos:
            with self.subTest(crudo=crudo):
                self.assertEqual(self._titular(crudo), esperado)

    def test_iniciales_con_evidencia_siguen_saliendo(self):
        casos = [
            ("FM FICTICIO MARIA", "Ficticio Maria"),
            ("CAC) FICTICIO CINCO", "Ficticio Cinco"),
            ("AFP MARTIN FICTICIA", "Martin Ficticia"),
            ("Sy FICTICIO SEIS", "Ficticio Seis"),
        ]
        for crudo, esperado in casos:
            with self.subTest(crudo=crudo):
                self.assertEqual(self._titular(crudo), esperado)

    def test_conserva_final_de_dos_letras(self):
        casos = [
            ("Ficticio Marcelo Ra", "Ficticio Marcelo Ra"),
            ("Ficticia Maria Ce", "Ficticia Maria Ce"),
            ("Ficticio Ignacio Ma", "Ficticio Ignacio Ma"),
            ("Ficticio Marcelo Ed", "Ficticio Marcelo Ed"),
        ]
        for crudo, esperado in casos:
            with self.subTest(crudo=crudo):
                self.assertEqual(self._titular(crudo), esperado)

    def test_conserva_final_de_una_letra_mayuscula(self):
        casos = [
            ("Ficticio Pedro Jose Y", "Ficticio Pedro Jose Y"),
            ("Ficticia Karina A", "Ficticia Karina A"),
            ("Ficticio Pedro E.", "Ficticio Pedro E"),
        ]
        for crudo, esperado in casos:
            with self.subTest(crudo=crudo):
                self.assertEqual(self._titular(crudo), esperado)

    def test_conserva_letra_suelta_en_el_medio(self):
        casos = [
            ("Fict A Vanesa Alejandra", "Fict A Vanesa Alejandra"),
            ("FICTICIO P JOSE", "Ficticio P Jose"),
            ("CAMPOS Y FICTICIOS SA", "Campos Y Ficticios Sa"),
            ("DANIEL A,FICTICIO", "Daniel A Ficticio"),
            ("VIERA DE L FICTICIO", "Viera De L Ficticio"),
        ]
        for crudo, esperado in casos:
            with self.subTest(crudo=crudo):
                self.assertEqual(self._titular(crudo), esperado)

    def test_conserva_comienzo_de_una_o_dos_letras(self):
        casos = [
            ("Pe A Sergio Ficticio", "Pe A Sergio Ficticio"),
            ("D Ficticio Marcelo", "D Ficticio Marcelo"),
            ("U Ates Ficticio Omar", "U Ates Ficticio Omar"),
        ]
        for crudo, esperado in casos:
            with self.subTest(crudo=crudo):
                self.assertEqual(self._titular(crudo), esperado)

    def test_conserva_solo_iniciales(self):
        self.assertEqual(self._titular("J     C     C"), "J C C")
        self.assertEqual(self._titular("R B G"), "R B G")

    def test_no_conserva_numero_en_razon_social_en_foto(self):
        self.assertEqual(
            self._titular("ASOC COOP FICTICIA N 40"),
            "Asoc Coop Ficticia",
        )

    def test_conserva_caracter_raro_entre_letras(self):
        self.assertEqual(self._titular("Mu#oz Ficticia"), "Mu#oz Ficticia")
        self.assertEqual(self._titular("Nu?ez Ficticio"), "Nu?ez Ficticio")

    def test_no_une_particulas_con_el_nombre(self):
        for crudo in ("De Ficticio", "Di Ficticio", "Da Ficticio"):
            with self.subTest(crudo=crudo):
                self.assertEqual(self._titular(crudo), crudo)

    def test_quita_ruido_de_letras_minusculas_al_comienzo(self):
        casos = [
            ("e FICTICIO OMAR", "Ficticio Omar"),
            ("e e e Ficticio Uma", "Ficticio Uma"),
            ("oO e Ficticia Vera", "Ficticia Vera"),
            ("Oe Ficticio Palacio", "Ficticio Palacio"),
        ]
        for crudo, esperado in casos:
            with self.subTest(crudo=crudo):
                self.assertEqual(self._titular(crudo), esperado)

    def test_quita_digito_o_letra_minuscula_al_final(self):
        self.assertEqual(self._titular("Ficticia Soledad 7"), "Ficticia Soledad")
        self.assertEqual(self._titular("Ficticio Edga y"), "Ficticio Edga")

    def test_quita_banco_pegado_al_nombre_en_foto(self):
        numero = _cbu("07200000000000010000")
        casos = [
            ("FICTICIO DIEGO BANCOSANTANDERRIOS.A", "Ficticio Diego"),
            ("FICTICIO DIEGO BANCOGALICIA", "Ficticio Diego"),
        ]
        for nombre, esperado in casos:
            with self.subTest(nombre=nombre):
                texto = (
                    f"{nombre}\n"
                    "CUIT 27-12345678-0\n"
                    f"CBU/CVU {numero}\n"
                )
                self.assertEqual(extraer_datos(texto)["titular"], esperado)


if __name__ == "__main__":
    unittest.main()
