import io
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app as app_mod


def _zip_bytes(miembros):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for nombre, contenido in miembros:
            zf.writestr(nombre, contenido)
    return buf.getvalue()


class TestSubidaPartes(unittest.TestCase):
    def setUp(self):
        self.client = app_mod.app.test_client()
        self._bases = []

    def tearDown(self):
        for base in self._bases:
            shutil.rmtree(base, ignore_errors=True)
        for tmp in list(app_mod._sessions.values()):
            try:
                shutil.rmtree(Path(tmp), ignore_errors=True)
            except Exception:
                pass
        app_mod._sessions.clear()
        super().tearDown()

    def _crear_sesion(self, sid):
        base = Path(tempfile.mkdtemp(prefix="ocr-test-"))
        self._bases.append(base)
        tmp = base / "sub1" / "sub2"
        tmp.mkdir(parents=True)
        app_mod._sessions[sid] = tmp
        return base, tmp

    def _post_chunk(self, sid, name, offset, total, data):
        params = {}
        if sid is not None:
            params["session"] = sid
        if name is not None:
            params["name"] = name
        if offset is not None:
            params["offset"] = offset
        if total is not None:
            params["total"] = total
        return self.client.post(
            "/upload-chunk",
            query_string=params,
            data=data,
            content_type="application/octet-stream",
        )

    def _enviar_en_partes(self, sid, name, contenido, partes):
        total = len(contenido)
        tam = max(1, (total + partes - 1) // partes)
        offset = 0
        respuestas = []
        while offset < total:
            trozo = contenido[offset:offset + tam]
            respuestas.append(self._post_chunk(sid, name, offset, total, trozo))
            offset += len(trozo)
        return respuestas

    def test_zip_en_partes_extrae_imagenes_identicas(self):
        sid = "s-zip"
        base, tmp = self._crear_sesion(sid)
        miembros = [
            ("uno.png", b"PNG-FICTICIO-UNO-" * 8),
            ("dos.jpg", b"JPG-FICTICIO-DOS-" * 6),
            ("tres.webp", b"WEBP-FICTICIO-TRES-" * 4),
        ]
        zip_bytes = _zip_bytes(miembros)
        respuestas = self._enviar_en_partes(sid, "lote.zip", zip_bytes, 4)
        self.assertGreaterEqual(len(respuestas), 3)
        for resp in respuestas:
            self.assertEqual(resp.status_code, 200, resp.get_data(as_text=True))
            self.assertEqual(resp.get_data(as_text=True).strip(), "OK")
        for nombre, contenido in miembros:
            destino = tmp / nombre
            self.assertTrue(destino.exists(), nombre)
            self.assertEqual(destino.read_bytes(), contenido)
        self.assertFalse((tmp / "lote.zip.part").exists())
        self.assertFalse((tmp / "lote.zip").exists())
        self.assertEqual(
            {p.name for p in tmp.iterdir()},
            {"uno.png", "dos.jpg", "tres.webp"},
        )

    def test_imagen_en_partes_queda_con_su_nombre(self):
        sid = "s-img"
        base, tmp = self._crear_sesion(sid)
        contenido = bytes(range(1, 120))
        respuestas = self._enviar_en_partes(sid, "captura.png", contenido, 4)
        self.assertGreaterEqual(len(respuestas), 3)
        for resp in respuestas:
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.get_data(as_text=True).strip(), "OK")
        self.assertEqual((tmp / "captura.png").read_bytes(), contenido)
        self.assertFalse((tmp / "captura.png.part").exists())
        self.assertEqual({p.name for p in tmp.iterdir()}, {"captura.png"})

    def test_409_no_modifica_lo_recibido_y_permite_continuar(self):
        sid = "s-409"
        base, tmp = self._crear_sesion(sid)
        zip_bytes = _zip_bytes([("foto.png", b"DATOS-FICTICIOS-FOTO")])
        total = len(zip_bytes)
        primera = zip_bytes[:12]
        resto = zip_bytes[12:]
        r1 = self._post_chunk(sid, "paquete.zip", 0, total, primera)
        self.assertEqual(r1.status_code, 200)
        part = tmp / "paquete.zip.part"
        self.assertTrue(part.exists())
        self.assertEqual(part.read_bytes(), primera)
        r2 = self._post_chunk(sid, "paquete.zip", len(primera) + 5, total, resto[:5])
        self.assertEqual(r2.status_code, 409)
        self.assertEqual(part.read_bytes(), primera)
        r3 = self._post_chunk(sid, "paquete.zip", len(primera), total, resto)
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(r3.get_data(as_text=True).strip(), "OK")
        self.assertEqual((tmp / "foto.png").read_bytes(), b"DATOS-FICTICIOS-FOTO")
        self.assertFalse(part.exists())

    def test_400_casos_invalidos(self):
        _, tmp = self._crear_sesion("s-400")
        datos = b"abcd"

        casos = [
            ("sin_session", None, "a.png", 0, len(datos), datos),
            ("sin_name", "s-400", None, 0, len(datos), datos),
            ("sin_offset", "s-400", "a.png", None, len(datos), datos),
            ("sin_total", "s-400", "a.png", 0, None, datos),
            ("offset_no_entero", "s-400", "a.png", "x", len(datos), datos),
            ("total_no_entero", "s-400", "a.png", 0, "tres", datos),
            ("offset_mas_cuerpo_mayor", "s-400", "a.png", 0, 3, datos),
            ("extension_invalida", "s-400", "nota.txt", 0, len(datos), datos),
        ]
        for etiqueta, sid, name, offset, total, data in casos:
            with self.subTest(caso=etiqueta):
                resp = self._post_chunk(sid, name, offset, total, data)
                self.assertEqual(resp.status_code, 400, etiqueta)

        with self.subTest(caso="zip_danado"):
            sid = "s-400-zip"
            _, tmp_zip = self._crear_sesion(sid)
            roto = b"esto no es un zip valido \x00\x01\x02"
            resp = self._post_chunk(sid, "roto.zip", 0, len(roto), roto)
            self.assertEqual(resp.status_code, 400)
            self.assertFalse((tmp_zip / "roto.zip.part").exists())

    def test_ruta_maliciosa_en_name_no_escribe_fuera(self):
        sid = "s-ruta-name"
        base, tmp = self._crear_sesion(sid)
        nombre_rel = "../../intruso_name_9f3a.png"
        escape_dos = (tmp / ".." / ".." / "intruso_name_9f3a.png").resolve()
        escape_uno = (tmp / ".." / "intruso_name_9f3a.png").resolve()
        datos = b"IMAGEN-FICTICIA-NAME"
        resp = self._post_chunk(sid, nombre_rel, 0, len(datos), datos)
        self.assertIn(resp.status_code, (200, 400))
        self.assertFalse(escape_dos.exists())
        self.assertFalse(escape_uno.exists())
        if resp.status_code == 200:
            self.assertTrue((tmp / "intruso_name_9f3a.png").exists())
            self.assertEqual(
                (tmp / "intruso_name_9f3a.png").read_bytes(), datos
            )
            self.assertFalse((tmp / "intruso_name_9f3a.png.part").exists())
        self.assertFalse((base / "intruso_name_9f3a.png").exists())

    def test_ruta_maliciosa_y_no_imagenes_dentro_del_zip(self):
        sid = "s-ruta-zip"
        base, tmp = self._crear_sesion(sid)
        zip_bytes = _zip_bytes([
            ("../../intruso_zip_7b2c.png", b"INTRUSO"),
            ("carpeta/sub/ok.png", b"OK-IMAGEN"),
            ("carpeta/otra.jpg", b"JPG-IMAGEN"),
            ("nota.txt", b"NO-ES-IMAGEN"),
            ("script.sh", b"#!/bin/sh"),
            ("malo.exe", b"MZ"),
        ])
        respuestas = self._enviar_en_partes(sid, "paquete.zip", zip_bytes, 3)
        for resp in respuestas:
            self.assertEqual(resp.status_code, 200)
        escape_dos = (tmp / ".." / ".." / "intruso_zip_7b2c.png").resolve()
        escape_uno = (tmp / ".." / "intruso_zip_7b2c.png").resolve()
        self.assertFalse(escape_dos.exists())
        self.assertFalse(escape_uno.exists())
        self.assertFalse((base / "intruso_zip_7b2c.png").exists())
        self.assertEqual((tmp / "intruso_zip_7b2c.png").read_bytes(), b"INTRUSO")
        self.assertEqual((tmp / "ok.png").read_bytes(), b"OK-IMAGEN")
        self.assertEqual((tmp / "otra.jpg").read_bytes(), b"JPG-IMAGEN")
        self.assertFalse((tmp / "carpeta").exists())
        self.assertFalse((tmp / "sub").exists())
        self.assertEqual(
            {p.name for p in tmp.iterdir()},
            {"intruso_zip_7b2c.png", "ok.png", "otra.jpg"},
        )
        self.assertFalse((tmp / "paquete.zip.part").exists())

    def test_zip_no_pisa_imagen_existente(self):
        sid = "s-no-pisa"
        base, tmp = self._crear_sesion(sid)
        (tmp / "uno.png").write_bytes(b"ORIGINAL")
        zip_bytes = _zip_bytes([
            ("uno.png", b"NUEVO"),
            ("dos.png", b"DOS"),
        ])
        respuestas = self._enviar_en_partes(sid, "paquete.zip", zip_bytes, 2)
        for resp in respuestas:
            self.assertEqual(resp.status_code, 200)
        self.assertEqual((tmp / "uno.png").read_bytes(), b"ORIGINAL")
        self.assertEqual((tmp / "dos.png").read_bytes(), b"DOS")

    def test_upload_batch_sigue_funcionando(self):
        sid = "s-batch"
        base, tmp = self._crear_sesion(sid)
        zip_bytes = _zip_bytes([
            ("a.png", b"AAA"),
            ("b.jpg", b"BBB"),
            ("nota.txt", b"IGNORAR"),
        ])
        resp = self.client.post(
            "/upload-batch",
            data={
                "session": sid,
                "files": [
                    (io.BytesIO(zip_bytes), "lote.zip"),
                    (io.BytesIO(b"CCC"), "suelta.png"),
                ],
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_data(as_text=True).strip(), "OK")
        self.assertEqual((tmp / "a.png").read_bytes(), b"AAA")
        self.assertEqual((tmp / "b.jpg").read_bytes(), b"BBB")
        self.assertEqual((tmp / "suelta.png").read_bytes(), b"CCC")
        self.assertFalse((tmp / "nota.txt").exists())
        self.assertFalse((tmp / "lote.zip").exists())
        self.assertEqual(
            {p.name for p in tmp.iterdir()},
            {"a.png", "b.jpg", "suelta.png"},
        )

    def test_upload_commit_recibe_imagenes_de_la_sesion(self):
        sid = "s-commit"
        base, tmp = self._crear_sesion(sid)
        uno = b"PNG-UNO-COMMIT"
        dos = b"JPG-DOS-COMMIT"
        r1 = self._post_chunk(sid, "uno.png", 0, len(uno), uno)
        self.assertEqual(r1.status_code, 200)
        r2 = self._post_chunk(sid, "dos.jpg", 0, len(dos), dos)
        self.assertEqual(r2.status_code, 200)
        with patch.object(app_mod, "_start_job", return_value="OK") as mock_start:
            resp = self.client.post(
                "/upload-commit",
                json={"session": sid, "engine": app_mod.ENGINES[0]["name"]},
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_data(as_text=True).strip(), "OK")
        self.assertTrue(mock_start.called)
        args = mock_start.call_args.args
        imagenes = args[1]
        self.assertEqual(
            sorted(Path(p).name for p in imagenes),
            ["dos.jpg", "uno.png"],
        )
        for p in imagenes:
            self.assertEqual(Path(p).parent, tmp)


if __name__ == "__main__":
    unittest.main()
