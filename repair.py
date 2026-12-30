"""
Fase 2: Reparación por campo.
Lee un CSV existente, detecta campos vacíos (CBU/CUIT/banco),
reprocesa cada fila con el motor específico del campo faltante.

Prioridad: CBU (Tesseract) → CUIT (RapidOCR) → Banco (EasyOCR)

USO:
    python repair.py --csv resultados/resultado1.csv --carpeta ./imagenes
"""

import csv
import argparse
import re
import unicodedata
from pathlib import Path
from PIL import Image

from bancos_cbu import banco_por_cbu, cbu_valido, cuit_valido, es_cvu
from extractor_transferencias import (
    BANCOS_CONOCIDOS,
    extraer_datos,
    es_imagen_apaisada,
    variantes_apaisadas,
    ocr_tesseract_pil,
    cbu_numero_leido,
    es_titular_banco,
    titular_pregunta_incompleto,
    titular_releido_mejor,
    releer_titular_pregunta_vertical,
    releer_titular_recorte,
    _quitar_banco_pegado_titular,
)

CAMPOS_REPARAR = [
    ("CBU",   "tesseract"),
    ("CUIT",  "rapidocr"),
    ("banco", "tesseract_banco"),
]


def _campo_vacio(valor: str) -> bool:
    return not valor or valor.strip() == ""


def _ocr_banco_crop(img: Image.Image, debug_path: Path = None) -> str:
    import numpy as np, cv2, pytesseract, shutil, platform
    if platform.system() == "Windows":
        pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    else:
        pytesseract.pytesseract.tesseract_cmd = shutil.which("tesseract") or "/usr/bin/tesseract"
    w, h = img.size
    # zona amplia cubre badge con nombres de 1, 2 o 3 líneas
    crop = img.crop((0, int(h * 0.20), w, int(h * 0.45)))
    arr  = np.array(crop.convert("RGB"))
    gray = np.min(arr, axis=2).astype(np.uint8)
    if gray.mean() < 128:
        gray = cv2.bitwise_not(gray)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    gray  = clahe.apply(gray)
    gray  = cv2.resize(gray, (gray.shape[1] * 2, gray.shape[0] * 2), interpolation=cv2.INTER_LANCZOS4)
    _, gray = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    prepr = Image.fromarray(gray)
    if debug_path:
        prepr.save(str(debug_path))
    return pytesseract.image_to_string(prepr, lang="spa+eng", config="--psm 6 --oem 1")


def _fondo_casi_blanco(img: Image.Image) -> bool:
    import numpy as np
    arr = np.array(img.convert("L"))
    if arr.size == 0:
        return False
    borde = np.concatenate([arr[0, :], arr[-1, :], arr[:, 0], arr[:, -1]])
    return float(np.median(borde)) >= 235.0


def _recortar_franja_izquierda(img: Image.Image, fraccion: float = 0.12) -> Image.Image:
    w, h = img.size
    return img.crop((int(w * fraccion), 0, w, h))


def _clave_titulo(texto: str) -> str:
    norm = unicodedata.normalize("NFD", texto).encode("ascii", "ignore").decode().lower()
    return " ".join(norm.split())


def _titular_util(texto: str) -> bool:
    return bool(texto and texto.strip() and not es_titular_banco(texto))


def _cbu_candidato(texto: str, datos: dict) -> str:
    numero = cbu_numero_leido(texto)
    if numero and cbu_valido(numero):
        return "N/A" if numero.startswith("000") else numero
    candidato = (datos.get("CBU") or "").strip()
    if candidato and candidato != "N/A" and cbu_valido(candidato):
        return "N/A" if candidato.startswith("000") else candidato
    return ""


def _titular_sospechoso(texto: str) -> bool:
    if not texto:
        return False
    for palabra in texto.replace(",", " ").split():
        if len(palabra) >= 13 and palabra.isalpha():
            return True
    return False


def _calidad_titulo(texto: str) -> int:
    palabras = [p for p in texto.replace(",", " ").split() if p]
    buenas = sum(
        1 for p in palabras
        if 2 <= len(p) <= 12 and re.fullmatch(r"[A-Za-zÁÉÍÓÚÜáéíóúüÑñ'\-]+", p)
    )
    largas = sum(1 for p in palabras if len(p) > 12)
    return buenas - 2 * largas


def _normalizar_banco(texto: str) -> str:
    norm = unicodedata.normalize("NFD", texto or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r'[^a-z0-9]+', ' ', norm).strip()


def _banco_conocido(texto: str) -> str:
    norm = _normalizar_banco(texto)
    if not norm:
        return ""
    for banco in BANCOS_CONOCIDOS:
        if norm == _normalizar_banco(banco):
            return banco
    if re.search(r'\bnacion\b', norm):
        return "Nación"
    for banco in BANCOS_CONOCIDOS:
        clave = _normalizar_banco(banco)
        if len(clave) >= 4 and re.search(rf'\b{re.escape(clave)}\b', norm):
            return banco
    return ""


def _limpiar_banco_reparado(texto: str, cbu: str) -> str:
    texto = (texto or "").strip()
    if not texto:
        return ""
    conocido = _banco_conocido(texto)
    if conocido:
        return conocido
    if cbu and cbu_valido(cbu):
        return texto
    if re.search(r'[^A-Za-zÁÉÍÓÚÜáéíóúüÑñ .]', texto):
        return ""
    return texto if re.search(r'[A-Za-zÁÉÍÓÚÜáéíóúüÑñ]{3,}', texto) else ""


def _borde_derecho_circulo(img: Image.Image):
    import numpy as np
    import cv2
    arr = np.array(img.convert("RGB"))
    if arr.size == 0:
        return None
    alto, ancho = arr.shape[:2]
    tercio = arr[:, :max(1, ancho // 3)]
    hsv = cv2.cvtColor(tercio, cv2.COLOR_RGB2HSV)
    mascara = ((hsv[:, :, 0] >= 90) & (hsv[:, :, 0] <= 115) & (hsv[:, :, 1] > 120))
    if int(mascara.sum()) < 50:
        return None
    xs = np.where(mascara)[1]
    if xs.size == 0:
        return None
    return int(xs.max())


def _recortar_sin_circulo(img: Image.Image):
    borde = _borde_derecho_circulo(img)
    if borde is None:
        return None
    margen = max(2, int(img.width * 0.01))
    izquierda = min(img.width - 1, borde + margen)
    if izquierda <= 0:
        return None
    recorte = img.crop((izquierda, 0, img.width, img.height))
    if recorte.width < 2:
        return None
    return recorte


def _reparar_apaisada(img: Image.Image, fila: dict) -> dict:
    es_recorte = _fondo_casi_blanco(img)
    es_foto = not es_recorte

    cbu_original = (fila.get("CBU") or "").strip()
    cbu_es_na = cbu_original == "N/A"
    cbu_actual = cbu_original
    if not cbu_es_na and cbu_actual and not cbu_valido(cbu_actual):
        cbu_actual = ""

    cuit_original = (fila.get("CUIT") or "").strip()
    cuit_actual = cuit_original
    banco_actual = (fila.get("banco") or "").strip()

    titular_original = (fila.get("titular") or "").strip()
    titular_necesita = (not titular_original) or es_titular_banco(titular_original)
    titular_sospechoso = es_foto and _titular_sospechoso(titular_original)
    votar_titular = titular_necesita or titular_sospechoso
    titular_actual = "" if votar_titular else titular_original
    titulos: dict = {}
    orden = 0

    def agregar_titulo(texto: str, es_franja: bool, sin_circulo: bool):
        nonlocal orden
        if not _titular_util(texto):
            return
        clave = _clave_titulo(texto)
        if not clave:
            return
        peso = 2 if sin_circulo else 1
        if clave not in titulos:
            titulos[clave] = {
                "texto": texto, "n": 0, "cropped": False,
                "sin_circulo": False, "calidad": _calidad_titulo(texto), "orden": orden,
            }
            orden += 1
        titulos[clave]["n"] += peso
        if es_franja:
            titulos[clave]["cropped"] = True
        if sin_circulo:
            titulos[clave]["sin_circulo"] = True

    def aplicar_lectura(texto: str, es_franja: bool, sin_circulo: bool):
        nonlocal cbu_actual, cbu_es_na, cuit_actual, banco_actual
        datos = extraer_datos(texto)
        if not cbu_es_na:
            candidato = _cbu_candidato(texto, datos)
            if candidato:
                if candidato == "N/A":
                    if not (cbu_actual and cbu_valido(cbu_actual) and not es_cvu(cbu_actual)):
                        cbu_es_na = True
                        cbu_actual = "N/A"
                elif not (cbu_actual and cbu_valido(cbu_actual)):
                    cbu_actual = candidato
        if not (cuit_actual and cuit_valido(cuit_actual)):
            candidato = (datos.get("CUIT") or "").strip()
            if candidato and cuit_valido(candidato):
                cuit_actual = candidato
        candidato_banco = (datos.get("banco") or "").strip()
        if candidato_banco:
            if not _banco_conocido(banco_actual):
                if _banco_conocido(candidato_banco) or not banco_actual:
                    banco_actual = candidato_banco
        if votar_titular:
            agregar_titulo(datos.get("titular") or "", es_franja, sin_circulo)

    def estado_bien() -> bool:
        cbu_ok = cbu_es_na or bool(cbu_actual and cbu_valido(cbu_actual))
        cuit_ok = bool(cuit_actual and cuit_valido(cuit_actual))
        banco_ok = bool(banco_actual)
        if not (cbu_ok and cuit_ok and banco_ok):
            return False
        if votar_titular:
            if not titulos:
                return False
            if es_recorte and not any(v["cropped"] for v in titulos.values()):
                return False
        return True

    recorte_circulo = None
    if es_foto and votar_titular:
        try:
            recorte_circulo = _recortar_sin_circulo(img)
        except Exception:
            recorte_circulo = None

    lecturas = 0
    minimo_lecturas = 3 if (es_foto and votar_titular) else 0
    circulo_leido = False
    for variante in variantes_apaisadas(img):
        texto_var = ocr_tesseract_pil(variante)
        aplicar_lectura(texto_var, False, False)
        lecturas += 1
        if recorte_circulo is not None and not circulo_leido:
            texto_circulo = ocr_tesseract_pil(recorte_circulo)
            aplicar_lectura(texto_circulo, False, True)
            lecturas += 1
            circulo_leido = True
        if es_recorte and votar_titular:
            sin_franja = _recortar_franja_izquierda(variante)
            texto_franja = ocr_tesseract_pil(sin_franja)
            aplicar_lectura(texto_franja, True, False)
            lecturas += 1
        if estado_bien() and lecturas >= minimo_lecturas:
            break

    if votar_titular and titulos:
        mejor = sorted(
            titulos.values(),
            key=lambda v: (
                -v["n"],
                -v["calidad"],
                not v["sin_circulo"],
                not v["cropped"],
                v["orden"],
            ),
        )[0]
        titular_actual = mejor["texto"]
    elif votar_titular:
        titular_actual = "" if es_titular_banco(titular_original) else titular_original

    if cbu_es_na:
        fila["CBU"] = "N/A"
        cbu_final = "N/A"
    elif cbu_actual and cbu_valido(cbu_actual):
        fila["CBU"] = cbu_actual
        cbu_final = cbu_actual
    else:
        fila["CBU"] = ""
        cbu_final = ""

    if cuit_actual and cuit_valido(cuit_actual):
        fila["CUIT"] = cuit_actual
    elif not cuit_original:
        fila["CUIT"] = ""
    else:
        fila["CUIT"] = cuit_original

    banco_cbu = banco_por_cbu(cbu_final) if cbu_final and cbu_final != "N/A" else ""
    if banco_cbu:
        fila["banco"] = banco_cbu
    else:
        fila["banco"] = _limpiar_banco_reparado(banco_actual, cbu_final)
    if not es_recorte:
        titular_actual = _quitar_banco_pegado_titular(titular_actual)
    fila["titular"] = titular_actual
    return fila


def _ocr_con_motor(img, motor: str, debug_path: Path = None) -> str:
    if motor == "tesseract":
        from benchmark_ocr import ocr_tesseract
        return ocr_tesseract(img)
    elif motor == "tesseract_banco":
        return _ocr_banco_crop(img, debug_path=debug_path)
    elif motor == "rapidocr":
        from benchmark_ocr import ocr_rapidocr
        return ocr_rapidocr(img)
    elif motor == "easyocr":
        from benchmark_ocr import ocr_easyocr
        return ocr_easyocr(img)
    return ""


def reparar_csv(csv_path: Path, carpeta_imagenes: Path, on_log=None, stop_event=None, debug_dir: Path = None):
    def log(msg):
        print(msg)
        if on_log:
            on_log(msg)

    with open(csv_path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames or [])
        filas = list(reader)

    def _necesita_reparacion(fila):
        for campo, _ in CAMPOS_REPARAR:
            if campo == "CBU" and fila.get("CBU") == "N/A":
                continue
            if _campo_vacio(fila.get(campo, "")):
                return True
        return False

    def _titular_falta_o_es_banco(fila):
        titular = (fila.get("titular") or "").strip()
        return (not titular) or es_titular_banco(titular)

    def _tiene_valor_invalido(fila):
        cbu = (fila.get("CBU") or "").strip()
        if cbu and cbu != "N/A" and not cbu_valido(cbu):
            return True
        cuit = (fila.get("CUIT") or "").strip()
        if cuit and not cuit_valido(cuit):
            return True
        return False

    incompletas = []
    for i, fila in enumerate(filas):
        if _necesita_reparacion(fila):
            incompletas.append(i)
            continue
        cbu_fila = (fila.get("CBU") or "").strip()
        if cbu_fila != "N/A" and titular_pregunta_incompleto(fila.get("titular") or ""):
            incompletas.append(i)
            continue
        if (_titular_falta_o_es_banco(fila)
                or _tiene_valor_invalido(fila)
                or _titular_sospechoso(fila.get("titular") or "")):
            nombre = fila.get("imagen", "") or fila.get("name", "")
            img_path = carpeta_imagenes / nombre
            if not img_path.exists():
                continue
            try:
                with Image.open(img_path) as img_check:
                    es_apaisada_img = es_imagen_apaisada(img_check)
            except Exception:
                es_apaisada_img = False
            if es_apaisada_img:
                incompletas.append(i)

    if not incompletas:
        log("[Reparación] Sin campos vacíos. Nada que reparar.")
    else:
        log(f"[Reparación] {len(incompletas)} filas con campos vacíos")

    recuperados = 0
    cambios = 0
    ultimo_guardado = 0
    procesadas = 0
    if debug_dir:
        debug_dir.mkdir(parents=True, exist_ok=True)

    def guardar():
        with open(csv_path, "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(filas)

    incompletas_set = set(incompletas)
    for i, fila_original in enumerate(filas):
        if stop_event and stop_event.is_set():
            log("[Reparación] detenido por el usuario")
            break
        es_incompleta = i in incompletas_set
        cbu_fila = (fila_original.get("CBU") or "").strip()
        if not es_incompleta and cbu_fila == "N/A":
            continue
        fila = dict(fila_original)
        nombre = fila.get("imagen", "") or fila.get("name", "")
        img_path = carpeta_imagenes / nombre
        idx = i + 1

        if not img_path.exists():
            if es_incompleta:
                log(f"[{idx}/{len(filas)}] {nombre} - imagen no encontrada, skip")
            continue

        try:
            img = Image.open(img_path)
        except Exception as e:
            if es_incompleta:
                log(f"[{idx}/{len(filas)}] {nombre} - error al abrir imagen: {e}")
            else:
                log(f"[Reparación] {nombre}: imagen dañada, skip")
            continue

        procesadas += 1
        if procesadas % 50 == 0:
            log(f"[Reparación] progreso: {procesadas} de {len(filas)} imágenes")

        antes = dict(fila)
        error_reparacion = False
        try:
            if es_incompleta:
                if es_imagen_apaisada(img):
                    try:
                        fila = _reparar_apaisada(img, fila)
                    except Exception as e:
                        error_reparacion = True
                        log(f"[{idx}/{len(filas)}] {nombre}: error al reparar imagen: {e}")
                        continue
                else:
                    if ((fila.get("CBU") or "").strip() != "N/A"
                            and img.height > img.width
                            and titular_pregunta_incompleto(fila.get("titular") or "")):
                        try:
                            datos_titular = releer_titular_pregunta_vertical(img)
                        except Exception as e:
                            datos_titular = None
                            error_reparacion = True
                            log(f"[{idx}/{len(filas)}] {nombre}: titular error: {e}")
                        if datos_titular:
                            nuevo_titular = (datos_titular.get("titular") or "").strip()
                            if titular_releido_mejor(fila.get("titular") or "", nuevo_titular):
                                fila["titular"] = nuevo_titular
                                log(f"[{idx}/{len(filas)}] {nombre}: titular ok {nuevo_titular}")

                    for campo, motor in CAMPOS_REPARAR:
                        if campo == "CBU" and fila.get("CBU") == "N/A":
                            continue
                        if not _campo_vacio(fila.get(campo, "")):
                            continue

                        try:
                            debug_path = None
                            if debug_dir and motor == "tesseract_banco":
                                stem = Path(nombre).stem
                                debug_path = debug_dir / f"{stem}_banco_crop.png"
                            texto = _ocr_con_motor(img, motor, debug_path=debug_path)
                            datos = extraer_datos(texto)
                            valor = datos.get(campo, "")
                            if valor:
                                fila[campo] = valor
                                log(f"[{idx}/{len(filas)}] {nombre} - {campo} -> {motor} ok {valor}")
                            else:
                                log(f"[{idx}/{len(filas)}] {nombre} - {campo} -> {motor} sin dato")
                        except Exception as e:
                            error_reparacion = True
                            log(f"[{idx}/{len(filas)}] {nombre} - {campo} -> {motor} error: {e}")

            cbu_post = (fila.get("CBU") or "").strip()
            try:
                if (cbu_post != "N/A" and es_imagen_apaisada(img)
                        and _fondo_casi_blanco(img)):
                    releido = releer_titular_recorte(img)
                    if releido:
                        fila["titular"] = releido
            except Exception as e:
                if not error_reparacion:
                    log(f"[Reparación] {nombre}: error al releer el nombre: {e}")

            cambiados = [
                campo for campo in ("CBU", "CUIT", "banco", "titular")
                if (fila.get(campo) or "").strip() != (antes.get(campo) or "").strip()
            ]
            if cambiados:
                filas[i] = fila
                cambios += 1
                recuperados += sum(1 for c in cambiados if (fila.get(c) or "").strip())
                if es_incompleta and es_imagen_apaisada(img):
                    log(f"[{idx}/{len(filas)}] {nombre} - apaisada: {', '.join(cambiados)}")
                else:
                    log(f"[Reparación] {nombre}: {', '.join(cambiados)}")
                if cambios - ultimo_guardado >= 25:
                    guardar()
                    ultimo_guardado = cambios
        finally:
            img.close()

    if cambios > ultimo_guardado:
        guardar()

    log(f"[Reparación] completada: {recuperados} campos recuperados en {len(incompletas)} filas")


def postprocesar_csv(csv_path: Path, on_log=None):
    """
    1. Guarda backup con columna imagen como {stem}_full.csv
    2. Elimina filas con CBU = "N/A" (cuentas CVU)
    3. Elimina columna "imagen" del CSV final
    """
    with open(csv_path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fieldnames = list(reader.fieldnames or [])
        filas = list(reader)

    # backup con imagen
    backup_path = csv_path.with_name(csv_path.stem + "_full.csv")
    with open(backup_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(filas)
    print(f"[Post-proceso] Backup guardado: {backup_path.name}")

    # filtrar filas inválidas: sin titular, sin CBU y sin banco → imagen mal colocada
    antes = len(filas)
    def _es_valida(r):
        titular = r.get("titular", "").strip()
        cbu     = r.get("CBU", "").strip()
        banco   = r.get("banco", "").strip()
        return bool(titular) or (bool(cbu) and cbu != "N/A") or bool(banco)
    filas = [r for r in filas if _es_valida(r)]
    invalidas = antes - len(filas)
    if invalidas:
        msg = f"[Post-proceso] {invalidas} filas inválidas eliminadas (sin titular/CBU/banco)"
        print(msg)
        if on_log: on_log(msg)

    # filtrar CVU (CBU = "N/A")
    antes = len(filas)
    filas = [r for r in filas if r.get("CBU", "").strip() != "N/A"]
    eliminadas = antes - len(filas)
    msg = f"[Post-proceso] {eliminadas} filas CVU (N/A) eliminadas"
    print(msg)
    if on_log: on_log(msg)

    # quitar columna imagen
    campos_finales = [c for c in fieldnames if c != "imagen"]
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=campos_finales, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(filas)
    msg = f"[Post-proceso] CSV final: {len(filas)} filas → {csv_path.name}"
    print(msg)
    if on_log: on_log(msg)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Reparación de campos vacíos en CSV OCR")
    parser.add_argument("--csv", type=Path, required=True, help="CSV a reparar")
    parser.add_argument("--carpeta", type=Path, required=True, help="Carpeta con imágenes originales")
    args = parser.parse_args()

    if not args.csv.exists():
        print(f"ERROR: CSV '{args.csv}' no existe.")
        raise SystemExit(1)
    if not args.carpeta.exists():
        print(f"ERROR: carpeta '{args.carpeta}' no existe.")
        raise SystemExit(1)

    reparar_csv(args.csv, args.carpeta)
