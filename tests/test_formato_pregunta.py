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


class TestTitularPreguntaFicticio(unittest.TestCase):
    def _titular(self, nombre):
        lineas = [
            "¿Le querés transferir a",
            f"{nombre}?",
            "CUIT: 27 - 12345678 - 0",
            "Banco G Provincia BA",
            "CBU 0140000000000000000001",
            "No es a quien busco",
        ]
        return TestFormatoPregunta._titular_por_pregunta(self, lineas)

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

    def test_conserva_numero_en_razon_social(self):
        self.assertEqual(
            self._titular("ASOC COOP FICTICIA N 40"),
            "Asoc Coop Ficticia N 40",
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

    def test_l_minuscula_inicial_solo_es_i_ante_consonante(self):
        casos = [
            ("Avila lvan Ficticio", "Avila Ivan Ficticio"),
            ("lvone Ficticio", "Ivone Ficticio"),
            ("lris Ficticio", "Iris Ficticio"),
            ("Jose luis Ficticio", "Jose Luis Ficticio"),
            ("lara Ficticia", "Lara Ficticia"),
            ("llanos Ficticio", "Llanos Ficticio"),
            ("Ficticio Marcelo lg", "Ficticio Marcelo Ig"),
        ]
        for crudo, esperado in casos:
            with self.subTest(crudo=crudo):
                self.assertEqual(self._titular(crudo), esperado)

    def test_conserva_pedazos_de_dos_letras_por_ene_partida(self):
        casos = [
            ("Nu Ez Vanesa Ficticia", "Nu Ez Vanesa Ficticia"),
            ("MU OZ FICTICIO WALTER", "Mu Oz Ficticio Walter"),
        ]
        for crudo, esperado in casos:
            with self.subTest(crudo=crudo):
                self.assertEqual(self._titular(crudo), esperado)


class TestTitularReleidoMejor(unittest.TestCase):
    def test_mejora_letra_corregida(self):
        self.assertTrue(extractor.titular_releido_mejor("Rf Ficticio", "Carla Ficticio"))

    def test_no_acepta_mismas_palabras_en_otro_orden(self):
        self.assertFalse(extractor.titular_releido_mejor("Li Wei", "Wei Li"))

    def test_no_acepta_otro_dudoso_ni_otro_nombre(self):
        self.assertFalse(extractor.titular_releido_mejor("Rf Ficticio", "Xy Ficticio"))
        self.assertFalse(extractor.titular_releido_mejor("Rf Ficticio", "Otra Persona"))

    def test_vacio_pasa_a_nombre_completo(self):
        self.assertTrue(extractor.titular_releido_mejor("", "Carla Ficticia"))

    def test_completar_vertical_no_reemplaza_por_peor(self):
        from unittest import mock
        datos = {"titular": "Li Wei", "banco": "Galicia", "CBU": "N/A", "CUIT": ""}
        with mock.patch.object(
            extractor, "releer_titular_pregunta_vertical",
            return_value={"titular": "Wei Li"},
        ):
            salida = extractor._completar_titular_pregunta_vertical(None, datos)
        self.assertEqual(salida["titular"], "Li Wei")


class TestReparacionTitularPreguntaVertical(unittest.TestCase):
    TEXTO_ZONA = (
        "¿Le querés transferir a\n"
        "CARLA BEATRIZ FICTICIA?\n"
        "CUIT: 27 - 12345678 - 0\n"
    )

    def _cbu(self, base20):
        base20 = str(base20)
        p7 = [int(x) for x in base20[:7]]
        p13 = [int(x) for x in base20[7:20].ljust(13, "0")]
        dv1 = (10 - sum(a * b for a, b in zip(p7, (7, 1, 3, 9, 7, 1, 3))) % 10) % 10
        dv2 = (10 - sum(a * b for a, b in zip(p13, (3, 9, 7, 1, 3, 9, 7, 1, 3, 9, 7, 1, 3))) % 10) % 10
        return "".join(map(str, p7)) + str(dv1) + "".join(map(str, p13)) + str(dv2)

    def _crear_caso(self, tmp, titular, cbu=None, imagen="vertical.png", dañada=False):
        from PIL import Image
        import csv
        ruta_img = Path(tmp) / imagen
        if dañada:
            ruta_img.write_bytes(b"no-es-una-imagen")
        else:
            Image.new("RGB", (120, 240), (255, 255, 255)).save(ruta_img)
        csv_path = Path(tmp) / "datos.csv"
        campos = ["imagen", "CBU", "CUIT", "titular", "banco"]
        fila = {
            "imagen": imagen,
            "CBU": cbu if cbu is not None else self._cbu("01400000000000000000"),
            "CUIT": "27-12345678-0",
            "titular": titular,
            "banco": "Galicia",
        }
        with open(csv_path, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=campos)
            writer.writeheader()
            writer.writerow(fila)
        return csv_path

    def _titular(self, csv_path):
        import csv
        with open(csv_path, encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))[0]["titular"]

    def test_vacio_se_completa_con_zona(self):
        import tempfile
        from unittest import mock
        import repair
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = self._crear_caso(tmp, "")
            with mock.patch("extractor_transferencias.ocr_tesseract_pil", return_value=self.TEXTO_ZONA):
                repair.reparar_csv(csv_path, Path(tmp))
            self.assertEqual(self._titular(csv_path), "Carla Beatriz Ficticia")

    def test_dudoso_se_corrige_con_zona(self):
        import tempfile
        from unittest import mock
        import repair
        self.assertTrue(extractor.titular_pregunta_incompleto("Rf Ficticio"))
        self.assertFalse(extractor.titular_pregunta_incompleto("La Ficticio"))
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = self._crear_caso(tmp, "Rf Ficticio")
            with mock.patch("extractor_transferencias.ocr_tesseract_pil", return_value=self.TEXTO_ZONA):
                repair.reparar_csv(csv_path, Path(tmp))
            self.assertEqual(self._titular(csv_path), "Carla Beatriz Ficticia")

    def test_relectura_peor_no_toca_fila_ni_loguea(self):
        import tempfile
        from unittest import mock
        import repair
        texto_otro = (
            "Queres transferir a\n"
            "OTRA PERSONA?\n"
            "CUIT: 27 - 12345678 - 0\n"
        )
        logs = []
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = self._crear_caso(tmp, "Rf Ficticio")
            with mock.patch("extractor_transferencias.ocr_tesseract_pil", return_value=texto_otro):
                repair.reparar_csv(csv_path, Path(tmp), on_log=logs.append)
            self.assertEqual(self._titular(csv_path), "Rf Ficticio")
        self.assertFalse(any("titular" in m for m in logs))
        self.assertTrue(any("0 campos recuperados" in m for m in logs))

    def test_otro_formato_no_se_toca(self):
        import tempfile
        from unittest import mock
        import repair
        texto_sin_pregunta = (
            "Titular: Carla Beatriz Ficticia\n"
            "CUIT: 27 - 12345678 - 0\n"
            "Galicia\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = self._crear_caso(tmp, "Rf Ficticio")
            with mock.patch("extractor_transferencias.ocr_tesseract_pil", return_value=texto_sin_pregunta):
                repair.reparar_csv(csv_path, Path(tmp))
            self.assertEqual(self._titular(csv_path), "Rf Ficticio")

    def test_fila_na_no_se_relee_y_se_elimina(self):
        import tempfile
        from unittest import mock
        import repair
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = self._crear_caso(tmp, "Rf Ficticio", cbu="N/A")
            with mock.patch("extractor_transferencias.ocr_tesseract_pil") as mock_ocr:
                repair.reparar_csv(csv_path, Path(tmp))
                mock_ocr.assert_not_called()
            self.assertEqual(self._titular(csv_path), "Rf Ficticio")
            repair.postprocesar_csv(csv_path)
            import csv
            with open(csv_path, encoding="utf-8", newline="") as f:
                self.assertEqual(list(csv.DictReader(f)), [])

    def test_imagen_danada_no_corta_el_lote(self):
        import tempfile
        from unittest import mock
        import repair
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = self._crear_caso(tmp, "", imagen="danada.png", dañada=True)
            import csv
            with open(csv_path, encoding="utf-8", newline="") as f:
                filas = list(csv.DictReader(f))
            filas.append({
                "imagen": "ok.png",
                "CBU": self._cbu("01400000000000000000"),
                "CUIT": "27-12345678-0",
                "titular": "",
                "banco": "Galicia",
            })
            from PIL import Image
            Image.new("RGB", (120, 240), (255, 255, 255)).save(Path(tmp) / "ok.png")
            with open(csv_path, "w", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=["imagen", "CBU", "CUIT", "titular", "banco"])
                writer.writeheader()
                writer.writerows(filas)
            with mock.patch("extractor_transferencias.ocr_tesseract_pil", return_value=self.TEXTO_ZONA):
                repair.reparar_csv(csv_path, Path(tmp))
            with open(csv_path, encoding="utf-8", newline="") as f:
                resultados = list(csv.DictReader(f))
            self.assertEqual(resultados[0]["titular"], "")
            self.assertEqual(resultados[1]["titular"], "Carla Beatriz Ficticia")


if __name__ == "__main__":
    unittest.main()
