"""
Extractor de datos bancarios desde imágenes de transferencia
Usa: Tesseract OCR local (sin API, sin costo)
Output: CSV con titular, banco, CBU, CUIT
        - Si la imagen muestra CVU en lugar de CBU → columna CBU = N/A
        - Un solo registro por titular (el primero encontrado); duplicados descartados

USO:
    # 1. Instalar Tesseract para Windows:
    #    https://github.com/UB-Mannheim/tesseract/wiki
    #    Instalar con idioma español (spa) incluido.
    #    Agregar al PATH: C:\\Program Files\\Tesseract-OCR

    # 2. Instalar dependencias Python:
    #    pip install pytesseract Pillow tqdm

    python extractor_transferencias.py --carpeta ./imagenes
    python extractor_transferencias.py --carpeta ./imagenes --workers 8
    python extractor_transferencias.py --carpeta ./imagenes --reanudar resultados/resultado1.csv
"""

import os
import csv
import re
import unicodedata
import argparse
import logging
from pathlib import Path
from datetime import datetime
from concurrent.futures import ProcessPoolExecutor, as_completed

import cv2
import numpy as np
import platform, shutil
import pytesseract
if platform.system() == "Windows":
    pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
else:
    pytesseract.pytesseract.tesseract_cmd = shutil.which("tesseract") or "/opt/homebrew/bin/tesseract"
from PIL import Image, ImageEnhance, ImageOps
from tqdm import tqdm
from bancos_cbu import banco_por_cbu, es_cvu, billetera_por_cvu, cbu_valido, cuit_valido

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
DEFAULT_WORKERS = 6

# Etiqueta CUIT tolerante a confusiones OCR (UIT, Curt, Cult, CUI...).
# Exige siempre el número completo 2-8-1 después de la etiqueta.
CUIT_ETIQUETA_RE = re.compile(
    r'\b(?:CUIT|CUIL|CURT|CULT|CUT|QUIT|CUI|UIT)(?:\s*/\s*CUIL)?\s*[:\-]?\s*'
    r'(\d{2})\s*[-\u2013]\s*(\d{8})\s*[-\u2013]\s*([\dO])',
    re.IGNORECASE,
)

CBU_ETIQUETA_RE = re.compile(r'\bC[VB&]U\b', re.IGNORECASE)
ETIQUETA_GENERICA_RE = re.compile(
    r'\bC[VB&]U\s*/\s*C[VB&]U\b',
    re.IGNORECASE,
)

BANCOS_CONOCIDOS = [
    "Nación", "Galicia", "Santander", "BBVA", "Macro", "HSBC", "Citibank",
    "Provincia BA", "Provincia", "Patagonia", "Supervielle", "Comafi",
    "Credicoop", "Industrial", "Brubank", "Mercado Pago", "PayMovil", "Uala", "Ualá",
    "NaranjaX", "Naranja X", "Nuevo Banco de Santa Fe", "Santa Fe",
    "Bind", "Wilobank", "Reba", "Lemon", "Personal Pay", "Modo", "Bapro",
    "Claro Pay", "YPF Virtual Wallet", "Bancor", "BPN", "ICBC",
    "Administradora San Juan SA", "Coopel", "Coopeplus",
]

# ──────────────────────────────────────────────
# LOGGING — se inicializa en main() para evitar que workers creen logs vacíos
# ──────────────────────────────────────────────
log = logging.getLogger(__name__)


def _setup_logging():
    logs_dir = Path(__file__).parent / "logs"
    logs_dir.mkdir(exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.FileHandler(logs_dir / f"extractor_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"),
            logging.StreamHandler(),
        ]
    )


# ──────────────────────────────────────────────
# EXTRACCIÓN OCR
# ──────────────────────────────────────────────
def _solo_letras(linea: str) -> str:
    """Quita caracteres basura del inicio (íconos OCR como f, e, ►, @, «) dejando solo texto."""
    return re.sub(r'^[^a-zA-ZáéíóúÁÉÍÓÚñÑ]+', '', linea).strip()


def _es_ruido_corto(s: str) -> bool:
    """True si un titular de 4+ palabras solo tiene palabras de 1 a 3 letras."""
    palabras = re.findall(r"[A-Za-zÁÉÍÓÚÜáéíóúüÑñ]+", s or "")
    return len(palabras) >= 4 and all(len(w) <= 3 for w in palabras)


_NO_LETRA_TITULAR = r"[^0-9A-Za-zÁÉÍÓÚÜáéíóúüÑñ]"


def _es_palabra_titular(palabra: str) -> bool:
    if re.fullmatch(rf"[{_LETRAS_TITULAR}]+(?:['\-][{_LETRAS_TITULAR}]+)*", palabra):
        return len(re.findall(rf"[{_LETRAS_TITULAR}]", palabra)) >= 2
    if re.fullmatch(rf"[{_LETRAS_TITULAR}]+{_NO_LETRA_TITULAR}[{_LETRAS_TITULAR}]+", palabra):
        return True
    return False


def _es_token_nombre(token: str, permitir_numeros: bool = False) -> bool:
    core = token.strip(",.;:?!")
    if not core:
        return False
    if re.fullmatch(rf"[{_LETRAS_TITULAR}]", core):
        return core.isupper()
    if _es_palabra_titular(core):
        return True
    if permitir_numeros and re.fullmatch(r"\d{2,4}", core):
        return True
    return False


def _es_nombre(s: str, permitir_numeros: bool = False) -> bool:
    """True si la cadena parece un nombre propio: 2+ palabras, letras/guion o inicial."""
    palabras = s.replace(",", " ").split()
    if len(palabras) < 2:
        return False
    if not all(_es_token_nombre(w, permitir_numeros) for w in palabras):
        return False
    return not _es_ruido_corto(s)


_RAZON_SOCIAL_RE = re.compile(
    r'(?i)(?<=\s)(s\.\s*r\.\s*l\.?|s\.\s*a\.(?:\s*u\.?)?)\s*$'
)


def _separar_sufijo_razon_social(raw: str) -> tuple[str, str]:
    s = (raw or "").strip()
    m = _RAZON_SOCIAL_RE.search(s)
    if not m:
        return s, ""
    resto = s[:m.start()].rstrip()
    if not resto:
        return s, ""
    return resto, m.group(1).strip()


def _corregir_l_inicial(tokens: list[str]) -> list[str]:
    """Corrige "l" inicial por "I" solo ante consonante distinta de "l" y en estilo título."""
    if _estilo_titular(tokens) != "titulo":
        return tokens
    corregidos = []
    for w in tokens:
        if (re.fullmatch(rf"l[{_LETRAS_TITULAR}]+", w)
                and _norm(w) not in _PARTICULAS_TITULAR
                and _norm(w) not in _NOMBRES_CORTOS_REALES):
            sig = _norm(w[1])
            if sig.isalpha() and sig not in "aeioul":
                w = "I" + w[1:]
        corregidos.append(w)
    return corregidos


def _limpiar_titular(raw: str, permitir_numeros: bool = False) -> str:
    """Filtra palabras válidas, conserva iniciales mayúsculas y capitaliza."""
    raw, sufijo = _separar_sufijo_razon_social(raw)
    bruto = [w.strip(",.;:?!") for w in raw.replace(",", " ").split()]
    bruto = [w for w in bruto if w]
    con_letras = [w for w in bruto if re.search(rf"[{_LETRAS_TITULAR}]", w)]
    todo_minuscula = bool(con_letras) and all(w.islower() for w in con_letras)
    bruto = _corregir_l_inicial(bruto)
    salida = []
    for i, w in enumerate(bruto):
        if re.fullmatch(rf"[{_LETRAS_TITULAR}]", w):
            if w.isupper():
                if (not permitir_numeros and i + 1 < len(bruto)
                        and re.fullmatch(r"\d+", bruto[i + 1])):
                    continue
                salida.append(w)
                continue
            if todo_minuscula and w in ("y", "e") and 0 < i < len(bruto) - 1:
                salida.append(w.capitalize())
            continue
        if _es_palabra_titular(w):
            salida.append(w.capitalize())
            continue
        if permitir_numeros and re.fullmatch(r"\d{2,4}", w):
            salida.append(w)
            continue
    limpio = " ".join(salida)
    if limpio and sufijo:
        limpio = f"{limpio} {sufijo}"
    return limpio


_LETRAS_TITULAR = r"A-Za-zÁÉÍÓÚÜáéíóúüÑñ"
_PARTICULAS_TITULAR = {
    "de", "del", "di", "da", "do", "dos", "la", "las", "le", "lo", "los",
    "van", "von", "der", "san", "santa", "mc",
}
_NOMBRES_CORTOS_REALES = {"ana", "luz", "paz", "lis", "eva"}
_REMBANCO = {
    "aires", "argentina", "anonima", "anonimo", "sociedad", "china",
    "nacion", "nacional", "buenos", "santa", "fe", "nuevo", "nueva",
}


def _estilo_titular(tokens: list[str]) -> str:
    utiles = []
    for token in tokens:
        limpio = token.strip(",.;:?!")
        if len(limpio) >= 2 and re.search(rf'[{_LETRAS_TITULAR}]', limpio):
            utiles.append(limpio)
    if not utiles:
        return ""
    mayus = sum(1 for t in utiles if t.isupper())
    titulo = sum(
        1 for t in utiles
        if t[:1].isupper() and t[1:].islower()
    )
    if mayus >= max(1, len(utiles) // 2 + len(utiles) % 2) and mayus > titulo:
        return "mayus"
    if titulo >= max(1, len(utiles) // 2 + len(utiles) % 2) and titulo >= mayus:
        return "titulo"
    return ""


def _coincide_estilo(token: str, estilo: str) -> bool:
    if len(token) == 1:
        return token.isupper()
    if estilo == "mayus":
        return token.isupper()
    if estilo == "titulo":
        return token[:1].isupper() and token[1:].islower()
    return True


def _ilegible_inicial(token: str) -> bool:
    norm_mayus = _norm(token).upper()
    return (
        2 <= len(token) <= 3 and token.isupper()
        and (not re.search(r'[AEIOU]', norm_mayus)
             or bool(re.search(r'[BCDFGHJKLMNÑPQRSTVWXZ]{2,}', norm_mayus)))
    )


def _es_solo_iniciales(tokens: list[str]) -> bool:
    return (len(tokens) >= 2
            and all(re.fullmatch(rf"[{_LETRAS_TITULAR}]", t) and t.isupper()
                    for t in tokens))


def _quitar_ruido_titular(raw: str, agresivo_inicio: bool = True,
                          permitir_numeros: bool = False) -> str:
    """Quita ruido del círculo de iniciales, símbolos pegados y sufijos espurios."""
    s = (raw or "").strip()
    letras = _LETRAS_TITULAR
    while s:
        prev = s
        s = re.sub(rf'^[^{letras}0-9]+', '', s).strip()
        s = re.sub(rf'^[{letras}]{{1,4}}\s*[\)\]\}}]\s*', '', s).strip()
        m = re.match(rf'^([{letras}]{{1,2}})\s+(?=[_.\-\u2013\u2014|])', s)
        if m:
            if _norm(m.group(1)) not in _PARTICULAS_TITULAR:
                s = s[m.end():].strip()
                continue
        if s == prev:
            break
    tokens = []
    for x in s.replace(",", " ").split():
        x = re.sub(r'^[_.\-\u2013\u2014|]+', '', x).strip(",.;:?!")
        if x and re.search(rf'[{letras}0-9]', x):
            tokens.append(x)
    tokens = _corregir_l_inicial(tokens)
    if _es_ruido_corto(" ".join(tokens)):
        return ""
    if not _es_solo_iniciales(tokens):
        while len(tokens) >= 2:
            actual = tokens[0]
            if not re.fullmatch(rf'[{letras}]+', actual):
                break
            norm_actual = _norm(actual)
            if len(actual) == 1:
                if actual.islower():
                    tokens = tokens[1:]
                    continue
                if actual.isupper() and agresivo_inicio:
                    if _estilo_titular(tokens[1:]) == "mayus":
                        tokens = tokens[1:]
                        continue
                break
            if len(actual) == 2:
                if actual.islower():
                    if norm_actual in _PARTICULAS_TITULAR:
                        break
                    tokens = tokens[1:]
                    continue
                if norm_actual in _PARTICULAS_TITULAR or norm_actual in _NOMBRES_CORTOS_REALES:
                    break
                if actual.isupper():
                    if _ilegible_inicial(actual):
                        tokens = tokens[1:]
                        continue
                    break
                if not agresivo_inicio and len(tokens) >= 2:
                    sig = tokens[1]
                    if (len(sig) == 2 and re.fullmatch(rf'[{letras}]+', sig)
                            and ((actual.isupper() and sig.isupper())
                                 or (_coincide_estilo(actual, "titulo")
                                     and _coincide_estilo(sig, "titulo")))):
                        break
                if re.fullmatch(rf'[{letras}]', tokens[1]) and tokens[1].isupper():
                    break
                tokens = tokens[1:]
                continue
            if len(actual) == 3 and _ilegible_inicial(actual):
                tokens = tokens[1:]
                continue
            break
    if len(tokens) >= 2:
        estilo = _estilo_titular(tokens[:-1]) or _estilo_titular(tokens)
        while len(tokens) > 1 and estilo:
            ultimo = tokens[-1].strip(",.;:?!")
            if not (1 <= len(ultimo) <= 3):
                break
            if not re.fullmatch(rf'[{letras}]+', ultimo):
                break
            norm_ultimo = _norm(ultimo)
            if norm_ultimo in _PARTICULAS_TITULAR or norm_ultimo in _NOMBRES_CORTOS_REALES:
                break
            if len(ultimo) == 1:
                if ultimo.isupper():
                    break
                tokens = tokens[:-1]
                continue
            if _coincide_estilo(ultimo, estilo):
                break
            tokens = tokens[:-1]
    if _es_ruido_corto(" ".join(tokens)):
        return ""
    return " ".join(tokens)


def _tokens_banco(linea: str) -> tuple[str, list[str]]:
    limpia = _quitar_ruido_titular(_solo_letras(linea))
    clave = _norm(limpia)
    clave = re.sub(r'\bs\.?\s*a\.?\s*u?\.?\b', ' ', clave)
    tokens = re.sub(r'[^a-z0-9]+', ' ', clave).split()
    return limpia, tokens


def _es_linea_banco(linea: str) -> bool:
    """True solo si toda la línea es un banco/billetera o continuación de su nombre."""
    limpia, tokens = _tokens_banco(linea)
    clave = _norm(limpia).strip(" .,:")
    if not clave:
        return False
    if re.search(r'\b(?:banco|billetera|bank)\b', clave):
        return True
    if re.fullmatch(r's\.?a\.?u?\.?', clave):
        return True
    if not tokens:
        return True
    empalabras = set(_REMBANCO)
    for b in BANCOS_CONOCIDOS:
        empalabras.update(_norm(b).split())
    empalabras.update({"of", "and", "industrial", "commercial", "y", "provincia", "banco"})
    juntos = " ".join(tokens)
    entidades = {_norm(b) for b in BANCOS_CONOCIDOS}
    if clave in entidades or juntos in entidades:
        return True
    borde = list(tokens)
    quitados = False
    while borde and len(borde[0]) <= 2 and borde[0] not in empalabras:
        borde.pop(0)
        quitados = True
    while borde and len(borde[-1]) <= 2 and borde[-1] not in empalabras and borde[-1] != "of":
        borde.pop()
        quitados = True
    if borde and all(t in empalabras for t in borde) and not (quitados and len(borde) < 2):
        return True
    if any(t in _REMBANCO for t in tokens):
        if re.search(r'[^A-Za-zÁÉÍÓÚÜáéíóúüÑñ0-9 ,.\'-]', limpia):
            return True
    return False


def es_titular_banco(titular: str) -> bool:
    return _es_linea_banco(titular)


def _quitar_banco_pegado_titular(titular: str) -> str:
    palabras = (titular or "").split()
    if len(palabras) < 2:
        return titular or ""
    ultima = re.sub(r'[^a-z0-9]', '', _norm(palabras[-1]))
    if not ultima.startswith("banco"):
        return titular
    resto = ultima[len("banco"):]
    for banco in BANCOS_CONOCIDOS:
        clave = re.sub(r'[^a-z0-9]', '', _norm(banco))
        if clave and resto.startswith(clave):
            return " ".join(palabras[:-1])
    return titular


def _tiene_palabra_corrupta(texto: str) -> bool:
    """True si un token mezcla 3+ letras seguidas con dígitos/símbolos (nombre OCR parcial)."""
    for token in texto.split():
        if not re.search(r"[a-zA-ZáéíóúüÁÉÍÓÚÜñÑ]{3,}", token):
            continue
        limpio = re.sub(
            rf"(?<=[{_LETRAS_TITULAR}]){_NO_LETRA_TITULAR}(?=[{_LETRAS_TITULAR}])",
            "",
            token,
        )
        if re.search(r"[^a-zA-ZáéíóúüÁÉÍÓÚÜñÑ,'\-]", limpio):
            return True
    return False


def _norm(s: str) -> str:
    return unicodedata.normalize("NFD", s).encode("ascii", "ignore").decode().lower()


def _es_banco(linea: str) -> bool:
    limpia = _norm(_solo_letras(linea))
    return any(_norm(b) in limpia for b in BANCOS_CONOCIDOS)


def _sin_ruido_logo(linea):
    """El logo del banco queda a la derecha del nombre y el OCR lo lee como 1-2 caracteres ("Md", "4d")."""
    # ponytail: un apellido real de 1-2 letras al final (ej. "Li") también se pierde
    palabras = linea.split()
    if len(palabras) > 2 and len(palabras[-1]) <= 2:
        palabras.pop()
    return " ".join(palabras)


def _es_linea_pregunta(linea: str) -> bool:
    return bool(re.search(r'quer\w*\s+transferir\s+a\b', _norm(linea)))


def _es_texto_aviso(linea: str) -> bool:
    norm = _norm(linea)
    return ("no esta en tus contactos" in norm
            or "no es a quien busco" in norm
            or "si el nombre no es" in norm
            or "no sigas" in norm)


def _es_pantalla_pregunta(lineas: list[str]) -> bool:
    return any(_es_linea_pregunta(l) for l in lineas)


def _es_pantalla_confirmacion(lineas: list[str]) -> bool:
    return _es_pantalla_pregunta(lineas) or any(_es_texto_aviso(l) for l in lineas)


def _titular_por_pregunta(lineas: list[str]) -> str:
    """Lee el titular desde la pregunta "¿Le querés transferir a ...?" hasta el "?" de cierre o la línea CUIT."""
    inicio = -1
    resto = ""
    for i, linea in enumerate(lineas):
        if _es_linea_pregunta(linea):
            m = re.search(r'transferir\s+a\b', linea, re.IGNORECASE)
            inicio = i
            resto = linea[m.end():].strip() if m else ""
            break
    if inicio < 0:
        return ""

    def _resultado(partes: list[str]) -> str:
        crudo = " ".join(partes)
        if _tiene_palabra_corrupta(crudo):
            return ""
        limpio = _quitar_ruido_titular(crudo, agresivo_inicio=False, permitir_numeros=True)
        titular = _limpiar_titular(limpio, permitir_numeros=True)
        return titular if len(titular.split()) >= 2 else ""

    partes: list[str] = []
    lineas_nombre = 0
    if resto:
        resto_limpio = resto.rstrip()
        if resto_limpio.endswith("?"):
            partes.append(resto_limpio[:-1])
            return _resultado(partes)
        if re.search(r"[a-zA-ZáéíóúüÁÉÍÓÚÜñÑ]", resto):
            partes.append(resto)
            lineas_nombre = 1

    for j in range(inicio + 1, len(lineas)):
        sig = lineas[j]
        if CUIT_ETIQUETA_RE.search(sig):
            return _resultado(partes)
        norm_sig = _norm(sig)
        if ("no es a quien busco" in norm_sig or "si el nombre no es" in norm_sig
                or "no sigas" in norm_sig
                or re.match(r'^(banco|alias|cb[uv])\b', _norm(_solo_letras(sig)))):
            return ""
        if lineas_nombre >= 4:
            return ""
        sig_limpia = sig.rstrip()
        if sig_limpia.endswith("?"):
            partes.append(sig_limpia[:-1])
            return _resultado(partes)
        partes.append(sig)
        lineas_nombre += 1
    return ""


def _limpiar_valor_banco(raw: str) -> str:
    """Quita íconos/ruido OCR al inicio de la fila 'Banco <valor>'."""
    valor = _solo_letras(raw)
    palabras = valor.split()
    while palabras and (
        len(palabras[0]) <= 2
        or (len(palabras[0]) <= 3 and len(set(palabras[0].lower())) == 1)
    ):
        palabras.pop(0)
    return " ".join(palabras)


def _es_badge_cvu_cbu(valor: str) -> bool:
    clave = re.sub(r'(.)\1+', r'\1', _norm(valor).strip())
    return clave in ("cvu", "cbu")


def _es_texto_app(linea: str) -> bool:
    return _norm(linea).strip() in {
        "nueva transferencia", "verifica los datos", "guardar cuenta",
        "titular de la cuenta", "transferencia", "transferir", "cuenta", "datos",
    }


def _banco_por_layout(lineas: list[str]) -> str:
    """"Nueva Transferencia": badge entre la línea CUIT y "Alias". "Verificá los datos": línea bajo "Banco"."""
    # Fila "Banco <valor>" en la misma línea (también en la pantalla de pregunta).
    for i, linea in enumerate(lineas):
        m = re.match(r'^banco\b(.*)$', _solo_letras(linea), re.IGNORECASE)
        if not m:
            continue
        resto = m.group(1).strip()
        if resto:
            valor = _limpiar_valor_banco(resto)
            if not valor or _es_badge_cvu_cbu(valor):
                return ""
            if _es_texto_aviso(valor) or _es_texto_app(valor) or re.search(r'\d{3,}', valor):
                continue
            return valor
        if i + 1 < len(lineas):
            sig = lineas[i + 1]
            valor = _limpiar_valor_banco(sig)
            # badge genérico "CVU"/"CBU", aviso de la app o ruido OCR no es una entidad
            if (len(valor) >= 3 and not _es_badge_cvu_cbu(valor)
                    and not _es_texto_aviso(sig) and not _es_texto_app(valor)
                    and not re.search(r'\d{3,}', valor)):
                return valor

    # En la pantalla "¿Le querés transferir a ...?" la línea tras CUIT es un aviso, no el banco.
    if _es_pantalla_confirmacion(lineas):
        return ""

    for i, linea in enumerate(lineas[:-1]):
        sig = lineas[i + 1]
        if (CUIT_ETIQUETA_RE.search(linea)
                and not re.search(r'\bAlias\b', sig, re.IGNORECASE)):
            if _es_texto_aviso(sig) or _es_texto_app(_solo_letras(sig)):
                continue
            valor = _limpiar_valor_banco(sig)
            if (len(valor) >= 3 and not _es_badge_cvu_cbu(valor)
                    and not re.search(r'\d{3,}', valor)):
                return valor
    return ""


def _es_linea_ruido_corta(linea: str, agresivo_inicio: bool = True,
                          permitir_numeros: bool = False) -> bool:
    palabras = _quitar_ruido_titular(
        _solo_letras(linea), agresivo_inicio=agresivo_inicio,
        permitir_numeros=permitir_numeros,
    ).split()
    if len(palabras) != 1:
        return False
    palabra = palabras[0].strip(",.;:?!")
    if not re.fullmatch(rf'[{_LETRAS_TITULAR}]{{1,3}}', palabra):
        return False
    norm = _norm(palabra)
    return norm not in _PARTICULAS_TITULAR and norm not in _NOMBRES_CORTOS_REALES


def _linea_plausible_nombre(linea: str, app_textos: set[str],
                            agresivo_inicio: bool = True,
                            permitir_numeros: bool = False) -> bool:
    if not linea or linea.strip().endswith("?"):
        return False
    if re.match(r'^titular\b', _norm(linea)):
        return False
    if _es_linea_ruido_corta(linea, agresivo_inicio, permitir_numeros):
        return False
    limpia = _solo_letras(linea)
    if not limpia:
        return False
    if _es_linea_banco(linea) or _es_linea_banco(limpia):
        return False
    if CUIT_ETIQUETA_RE.search(linea) or CBU_ETIQUETA_RE.search(linea):
        return False
    if re.search(r'\balias\b', _norm(limpia)):
        return False
    if re.search(r'\d{3,}', linea):
        return False
    limpia_ruido = _quitar_ruido_titular(
        limpia, agresivo_inicio=agresivo_inicio, permitir_numeros=permitir_numeros,
    )
    if _tiene_palabra_corrupta(limpia_ruido):
        return False
    for t in limpia_ruido.split():
        if re.fullmatch(r'\d+', t):
            continue
        if not re.search(rf'[{_LETRAS_TITULAR}]', t):
            return False
    clave = _norm(_limpiar_titular(limpia_ruido, permitir_numeros))
    if not clave or clave in app_textos:
        return False
    return True


def _titular_arriba_de_cuit(lineas: list[str], idx_cuit: int, app_textos: set[str],
                            agresivo_inicio: bool = True,
                            permitir_numeros: bool = False) -> str:
    i = idx_cuit - 1
    while i >= 0 and (
        _es_linea_banco(lineas[i])
        or _es_linea_ruido_corta(lineas[i], agresivo_inicio, permitir_numeros)
    ):
        i -= 1
    if i < 0:
        return ""

    linea_baja = lineas[i]
    if linea_baja.strip().endswith("?"):
        return ""
    if not _linea_plausible_nombre(linea_baja, app_textos,
                                   agresivo_inicio, permitir_numeros):
        return ""

    limpia_baja = _limpiar_titular(
        _quitar_ruido_titular(_solo_letras(linea_baja),
                              agresivo_inicio=agresivo_inicio,
                              permitir_numeros=permitir_numeros),
        permitir_numeros,
    )
    if not limpia_baja:
        return ""

    if i - 1 >= 0 and _linea_plausible_nombre(lineas[i - 1], app_textos,
                                               agresivo_inicio, permitir_numeros):
        limpia_alta = _limpiar_titular(
            _quitar_ruido_titular(_solo_letras(lineas[i - 1]),
                                  agresivo_inicio=agresivo_inicio,
                                  permitir_numeros=permitir_numeros),
            permitir_numeros,
        )
        combinado = _limpiar_titular(f"{limpia_alta} {limpia_baja}", permitir_numeros)
        if _es_nombre(combinado, permitir_numeros):
            if _es_linea_banco(combinado):
                return ""
            return combinado

    if _es_nombre(limpia_baja, permitir_numeros):
        if _es_linea_banco(limpia_baja):
            return ""
        return limpia_baja
    return ""


def _titular_antes_de_cuit(lineas: list[str], agresivo_inicio: bool = True,
                           permitir_numeros: bool = False) -> str:
    """Titular en las líneas previas al CUIT de un recorte o foto sin etiqueta "Titular"."""
    app_textos = {
        "nueva transferencia", "verifica los datos", "guardar cuenta",
        "titular de la cuenta", "no es a quien busco", "transferencia",
        "transferir", "cuenta", "datos",
    }
    for i in range(1, len(lineas)):
        if not CUIT_ETIQUETA_RE.search(lineas[i]):
            continue
        titular = _titular_arriba_de_cuit(
            lineas, i, app_textos, agresivo_inicio, permitir_numeros,
        )
        if titular:
            return titular
    return ""


def cbu_numero_leido(texto: str) -> str:
    """Devuelve el número de 22 dígitos leído (contiguo o unido en la línea CBU/CVU)."""
    m = re.search(r'(?<!\d)(\d{22})(?!\d)', texto)
    if m and cbu_valido(m.group(1)):
        return m.group(1)
    for linea in texto.splitlines():
        if not CBU_ETIQUETA_RE.search(linea):
            continue
        grupos = re.findall(r'\d+', linea)
        if len(grupos) < 2:
            continue
        juntos = "".join(grupos)
        if len(juntos) == 22 and cbu_valido(juntos):
            return juntos
    if m:
        return m.group(1)
    return ""


def extraer_datos(texto: str) -> dict:
    lineas = [l.strip() for l in texto.splitlines() if l.strip()]
    es_foto = bool(ETIQUETA_GENERICA_RE.search(texto))
    agresivo_inicio = es_foto
    permitir_numeros = not es_foto

    # ── TITULAR ──────────────────────────────────────────────────────────────
    # Ancla primaria: "TULAR DE LA CUENTA" (cubre "TITULAR" y el error OCR "FITUTAR")
    titular = ""
    # El OCR puede añadir ruido al rótulo por el logo que aparece a su lado.
    for i, linea in enumerate(lineas):
        m = re.match(r'^\s*TITULAR\b(.*)$', linea, re.IGNORECASE)
        if not m:
            continue
        resto = re.sub(r'^[\s:.\-]+', '', m.group(1)).strip()
        if resto:
            if _norm(resto).startswith("de la cuenta"):
                continue
            candidato = _sin_ruido_logo(resto)
            if _es_nombre(candidato, permitir_numeros) and not _es_linea_banco(candidato):
                titular = _limpiar_titular(candidato, permitir_numeros)
            break
        if i + 1 < len(lineas):
            candidato = _sin_ruido_logo(lineas[i + 1])
            if _es_nombre(candidato, permitir_numeros) and not _es_linea_banco(candidato):
                titular = _limpiar_titular(candidato, permitir_numeros)
                break
    for i, linea in enumerate(lineas):
        if titular:
            break
        if re.search(r'TU[LT]AR\s+DE\s+LA\s+CUENTA', linea, re.IGNORECASE):
            partes = []
            j = i + 1
            while j < len(lineas):
                sig = lineas[j]
                if CUIT_ETIQUETA_RE.search(sig):
                    break
                if re.search(r'\d{10,}', sig):   # número largo = CBU/alias → stop
                    break
                if _es_banco(sig):                # línea de banco → stop
                    break
                if len(_limpiar_titular(sig, permitir_numeros)) >= 3:   # descarta ruido OCR tipo ". la ."
                    partes.append(sig)
                j += 1
            titular = _limpiar_titular(" ".join(partes), permitir_numeros)
            break

    if not titular:
        titular = _titular_por_pregunta(lineas)
    pregunta_transferir = _es_pantalla_confirmacion(lineas)

    # Recorte sin etiqueta "Titular": nombre justo antes de "CUIT/CUIL".
    if not titular and not pregunta_transferir:
        for i, linea in enumerate(lineas):
            if re.match(r'^\s*CUIT\s*/\s*CUIL\s*$', linea, re.IGNORECASE) and i > 0:
                previa = _sin_ruido_logo(lineas[i - 1])
                if _es_nombre(previa, permitir_numeros) and not _es_linea_banco(previa):
                    titular = _limpiar_titular(previa, permitir_numeros)
                break

    if not titular and not pregunta_transferir:
        titular = _titular_antes_de_cuit(lineas, agresivo_inicio, permitir_numeros)

    if not titular and not pregunta_transferir and ETIQUETA_GENERICA_RE.search(texto):
        app_textos = {
            "nueva transferencia", "verifica los datos", "guardar cuenta",
            "titular de la cuenta", "no es a quien busco", "transferencia",
            "transferir", "cuenta", "datos",
        }
        bloque: list[str] = []
        for linea in lineas:
            if CUIT_ETIQUETA_RE.search(linea) or CBU_ETIQUETA_RE.search(linea):
                break
            if _es_linea_banco(linea):
                break
            if _linea_plausible_nombre(linea, app_textos,
                                       agresivo_inicio, permitir_numeros):
                bloque.append(_limpiar_titular(
                    _quitar_ruido_titular(
                        _solo_letras(linea),
                        agresivo_inicio=agresivo_inicio,
                        permitir_numeros=permitir_numeros,
                    ),
                    permitir_numeros,
                ))
        if bloque:
            combinado = _limpiar_titular(" ".join(bloque[-2:]), permitir_numeros)
            if _es_nombre(combinado, permitir_numeros) and not _es_linea_banco(combinado):
                titular = combinado

    # Fallback: primera línea post "Nueva Transferencia" que parece nombre propio
    if not titular and not pregunta_transferir:
        for i, linea in enumerate(lineas):
            if "TRANSFERENCIA" in linea.upper():
                for j in range(i + 1, min(i + 5, len(lineas))):
                    if _es_nombre(lineas[j], permitir_numeros):
                        titular = _limpiar_titular(lineas[j], permitir_numeros)
                        break
                break

    # ── CUIT ─────────────────────────────────────────────────────────────────
    # Exactamente XX-XXXXXXXX-X (2-8-1 dígitos). Corregir O→0 en dígito final.
    cuit = ""
    m = CUIT_ETIQUETA_RE.search(texto)
    if m:
        cuit = f"{m.group(1)}-{m.group(2)}-{m.group(3).replace('O', '0')}"

    # ── TIPO DE CUENTA ───────────────────────────────────────────────────────
    tipo_cuenta = ""
    etiqueta_generica = bool(ETIQUETA_GENERICA_RE.search(texto))
    if etiqueta_generica:
        tipo_cuenta = "CBU"
    elif re.search(r'\bCVU\b', texto, re.IGNORECASE):
        tipo_cuenta = "CVU"
    elif re.search(r'\bCBU\b', texto, re.IGNORECASE):
        tipo_cuenta = "CBU"

    # ── CBU ──────────────────────────────────────────────────────────────────
    # Exactamente 22 dígitos numéricos (ni 21 ni 23).
    cbu = ""
    numero_cbu = cbu_numero_leido(texto)
    if numero_cbu:
        # Regla BCRA: CVU empieza con 000, CBU no. Más fiable que la etiqueta leída por OCR.
        tipo_cuenta = "CVU" if es_cvu(numero_cbu) else "CBU"
        cbu = "N/A" if tipo_cuenta == "CVU" else numero_cbu
    elif tipo_cuenta == "CVU":
        cbu = "N/A"

    # ── BANCO ─────────────────────────────────────────────────────────────────
    # Buscar en TODAS las líneas (no solo tras CUIT) porque el layout varía.
    # Limpiar íconos OCR del inicio antes de comparar.
    banco = ""
    saltar_alias = False
    for linea in lineas:
        limpia = _norm(_solo_letras(linea))
        if saltar_alias:
            saltar_alias = False
            continue
        if re.match(r'^alias\b', limpia):
            saltar_alias = limpia == "alias"
            continue
        if re.fullmatch(r'[a-z0-9_-]+\.[a-z0-9._-]+', limpia):
            continue
        for b in BANCOS_CONOCIDOS:
            if _norm(b) in limpia:
                banco = b
                break
        if banco:
            break
    # Bancos/billeteras fuera de la lista: leer el valor por posición en el layout.
    if not banco:
        banco = _banco_por_layout(lineas)
    # El código de entidad (3 primeros dígitos de la CBU) es más fiable que el OCR del nombre.
    banco = banco_por_cbu(cbu) or banco
    if not banco and numero_cbu:
        banco = billetera_por_cvu(numero_cbu)

    if titular and (_es_linea_banco(titular) or _es_ruido_corto(titular)):
        titular = ""
    if es_foto and titular:
        titular = _quitar_banco_pegado_titular(titular)

    return {
        "titular": titular,
        "banco": banco,
        "CBU": cbu,
        "CUIT": cuit,
        "tipo_cuenta": tipo_cuenta,
    }


def opencv_preprocess(pil_img) -> Image.Image:
    """CLAHE + denoise + 2x upscale + adaptive threshold para maximizar legibilidad bancaria."""
    arr = np.array(pil_img.convert("RGB"))
    gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    if gray.mean() < 128:
        gray = cv2.bitwise_not(gray)
    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
    gray = clahe.apply(gray)
    gray = cv2.fastNlMeansDenoising(gray, h=10, templateWindowSize=7, searchWindowSize=21)
    gray = cv2.resize(gray, (gray.shape[1] * 2, gray.shape[0] * 2), interpolation=cv2.INTER_LANCZOS4)
    gray = cv2.adaptiveThreshold(
        gray, 255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        blockSize=31,
        C=10,
    )
    return Image.fromarray(gray)


def opencv_preprocess_colored(pil_img) -> Image.Image:
    """Min-channel trick: oscurece texto coloreado (verde/azul/naranja) sobre fondo blanco.
    Cubre logos bancarios como 'Provincia BA' en verde, 'Galicia' en azul, etc."""
    arr = np.array(pil_img.convert("RGB"))
    # min de canales R,G,B: texto de cualquier color saturado → oscuro; fondo blanco → 255
    gray = np.min(arr, axis=2).astype(np.uint8)
    if gray.mean() < 128:
        gray = cv2.bitwise_not(gray)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    gray = clahe.apply(gray)
    gray = cv2.resize(gray, (gray.shape[1] * 2, gray.shape[0] * 2), interpolation=cv2.INTER_LANCZOS4)
    gray = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, blockSize=25, C=8)
    return Image.fromarray(gray)


def opencv_preprocess_white_on_color(pil_img) -> Image.Image:
    """Max-channel invertido: oscurece texto blanco sobre fondo oscuro/coloreado."""
    arr = np.array(pil_img.convert("RGB"))
    # 255 - max: texto blanco → 0 (negro); fondo coloreado oscuro → más claro
    gray = (255 - np.max(arr, axis=2)).astype(np.uint8)
    if gray.mean() < 128:
        gray = cv2.bitwise_not(gray)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    gray = clahe.apply(gray)
    gray = cv2.resize(gray, (gray.shape[1] * 2, gray.shape[0] * 2), interpolation=cv2.INTER_LANCZOS4)
    gray = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, blockSize=25, C=8)
    return Image.fromarray(gray)


def opencv_preprocess_soft(pil_img) -> Image.Image:
    """Sin binarización agresiva: solo escala 2x + CLAHE suave.
    Preserva badges/pills con texto coloreado de mediano contraste que el adaptive threshold destruye."""
    arr = np.array(pil_img.convert("RGB"))
    # min-channel para texto coloreado sobre blanco
    gray = np.min(arr, axis=2).astype(np.uint8)
    if gray.mean() < 128:
        gray = cv2.bitwise_not(gray)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    gray = clahe.apply(gray)
    gray = cv2.resize(gray, (gray.shape[1] * 2, gray.shape[0] * 2), interpolation=cv2.INTER_LANCZOS4)
    # threshold global simple — no destruye badges de contraste medio
    _, gray = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return Image.fromarray(gray)


def es_imagen_apaisada(img) -> bool:
    return img.width > 2 * img.height


def variantes_apaisadas(img):
    """Variantes compartidas para fotos/recortes apaisados (web, consola y reparación)."""
    yield img
    try:
        from benchmark_ocr import opencv_preprocess as bench_opencv_preprocess
        yield bench_opencv_preprocess(img)
    except Exception:
        pass
    arr = np.array(img.convert("RGB"))
    gris = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
    for esc in (0.7, 1.5, 1, 2):
        g = cv2.resize(gris, None, fx=esc, fy=esc, interpolation=cv2.INTER_CUBIC)
        bg = cv2.GaussianBlur(cv2.dilate(g, np.ones((15, 15), np.uint8)), (0, 0), 25)
        n = cv2.divide(g, bg, scale=255)
        n = cv2.normalize(n, None, 0, 255, cv2.NORM_MINMAX)
        yield Image.fromarray(n)


def ocr_tesseract_pil(img) -> str:
    return pytesseract.image_to_string(img, lang="spa+eng", config="--psm 6 --oem 1")


_PARTICULAS_TITULAR_DUDOSO = _PARTICULAS_TITULAR | {"el"}


def titular_pregunta_incompleto(titular: str) -> bool:
    """True si el titular está vacío o es dudoso (2 palabras, primera de 1-2 letras no partícula)."""
    palabras = [p for p in (titular or "").replace(",", " ").split() if p]
    if not palabras:
        return True
    if len(palabras) != 2:
        return False
    primera = palabras[0].strip(".,;:")
    if not re.fullmatch(rf'[{_LETRAS_TITULAR}]{{1,2}}', primera):
        return False
    return _norm(primera) not in _PARTICULAS_TITULAR_DUDOSO


def _palabras_norm_titular(texto: str) -> list[str]:
    norm = _norm(texto or "").replace(",", " ")
    return [p for p in norm.split() if p]


def _palabra_coincide_titular(a: str, b: str) -> bool:
    if a == b:
        return True
    if len(a) < 5 or len(b) < 5 or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(1 for x, y in zip(a, b) if x != y) <= 1
    corta, larga = (a, b) if len(a) < len(b) else (b, a)
    i = j = diff = 0
    while i < len(corta) and j < len(larga):
        if corta[i] == larga[j]:
            i += 1
            j += 1
        else:
            diff += 1
            j += 1
            if diff > 1:
                return False
    return True


def titular_releido_mejor(viejo: str, nuevo: str) -> bool:
    viejo = (viejo or "").strip()
    nuevo = (nuevo or "").strip()
    if not nuevo:
        return False
    if not viejo:
        return True
    if titular_pregunta_incompleto(nuevo):
        return False
    palabras_viejo = _palabras_norm_titular(viejo)
    palabras_nuevo = _palabras_norm_titular(nuevo)
    if sorted(palabras_viejo) == sorted(palabras_nuevo) and palabras_viejo != palabras_nuevo:
        return False
    if palabras_viejo and not any(
        _palabra_coincide_titular(palabras_viejo[-1], p) for p in palabras_nuevo
    ):
        return False
    return True


def releer_titular_pregunta_vertical(img) -> dict | None:
    """Relee la zona del nombre (28%-50% alto, 2x LANCZOS) de una pantalla de pregunta vertical."""
    try:
        if not (img.height > img.width):
            return None
        ancho, alto = img.size
        zona = img.crop((0, int(alto * 0.28), ancho, int(alto * 0.50)))
        zona = zona.resize((zona.width * 2, zona.height * 2), Image.LANCZOS)
        texto = ocr_tesseract_pil(zona)
    except Exception:
        return None
    if not any(_es_linea_pregunta(l) for l in texto.splitlines()):
        return None
    datos = extraer_datos(texto)
    titular = (datos.get("titular") or "").strip()
    if len(titular.split()) < 2 or es_titular_banco(titular):
        return None
    return datos


def _titular_recorte_desde_texto(texto: str) -> tuple[bool, str]:
    lineas = [l.strip() for l in texto.splitlines() if l.strip()]
    idx_cuit = None
    for i, linea in enumerate(lineas):
        if CUIT_ETIQUETA_RE.search(linea):
            idx_cuit = i
            break
    if idx_cuit is None:
        return False, ""
    if idx_cuit == 0:
        return True, ""
    linea = lineas[idx_cuit - 1]
    if "destinatario" in _norm(linea):
        return True, ""
    if _tiene_palabra_corrupta(linea):
        return True, ""
    resto, sufijo = _separar_sufijo_razon_social(linea)
    limpio = _quitar_ruido_titular(
        _solo_letras(resto), agresivo_inicio=False, permitir_numeros=True,
    )
    titular = _limpiar_titular(limpio, permitir_numeros=True)
    if sufijo and titular:
        titular = f"{titular} {sufijo}"
    if not titular:
        return True, ""
    palabras = titular.split()
    if len(palabras) < 2 and not _es_solo_iniciales(palabras):
        return True, ""
    if _es_linea_banco(titular) or _es_ruido_corto(titular):
        return True, ""
    return True, titular


def releer_titular_recorte(img) -> str:
    """Relee el nombre de un recorte blanco apaisado sin escalar, usando CUIT/CUIL como ancla."""
    try:
        ancho, alto = img.size
        gris = img.convert("L")
        x0 = int(ancho * 0.13)
        zona = gris.crop((x0, 0, ancho, int(alto * 0.50)))
        texto = ocr_tesseract_pil(zona)
    except Exception:
        return ""
    hay_cuit, titular = _titular_recorte_desde_texto(texto)
    if not hay_cuit:
        try:
            zona = gris.crop((x0, 0, ancho, int(alto * 0.70)))
            texto = ocr_tesseract_pil(zona)
        except Exception:
            return ""
        hay_cuit, titular = _titular_recorte_desde_texto(texto)
    if not hay_cuit:
        return ""
    return titular


def _completar_titular_pregunta_vertical(img, datos: dict) -> dict:
    if not datos or not titular_pregunta_incompleto(datos.get("titular") or ""):
        return datos
    nuevos = releer_titular_pregunta_vertical(img)
    if not nuevos:
        return datos
    if not titular_releido_mejor(datos.get("titular") or "", nuevos.get("titular") or ""):
        return datos
    datos = dict(datos)
    datos["titular"] = nuevos["titular"]
    return datos


def _score(datos: dict) -> int:
    """Cuenta campos no vacíos (CBU=N/A cuenta como lleno, es CVU válido)."""
    return sum(1 for k in ("titular", "banco", "CBU", "CUIT")
               if datos.get(k) and datos[k] not in ("", None))


def _beep_progreso(pct: int):
    pass


_CONFIGS_ULTRA = [
    (1, None, 6, 1.0, 1.0),  # tamaño original, sin binarizar
    (1, 140,  6, 1.0, 1.0),  # tamaño original, binarizado
]

_CONFIGS_RAPIDAS = [
    (2, 140,  6, 1.0, 1.0),  # 2x, binarizado
    (2, None, 6, 1.0, 1.0),  # 2x, sin binarizar
    (2, 140,  4, 1.0, 1.0),  # PSM columna
    (2, 140,  3, 1.0, 1.0),  # PSM auto
]

_CONFIGS_FULL = [
    (2, 120,  6, 1.0, 1.0),  # umbral bajo
    (2, None, 4, 1.0, 1.0),  # sin binarizar PSM 4
    (2, 140, 11, 1.0, 1.0),  # texto disperso
    (2, 140,  6, 2.0, 1.0),  # alto contraste
    (2, 140,  6, 1.0, 2.0),  # alta nitidez
    (2, 140,  6, 2.0, 2.0),  # contraste + nitidez
    (1, 140,  6, 2.0, 2.0),  # sin upscale + realce
    (3, 140,  6, 1.0, 1.0),  # 3x upscale
    (2, 160,  6, 1.0, 1.0),  # umbral alto
    (2, 140,  6, 1.5, 1.5),  # realce moderado
]


def _ocr_intentos(img_original) -> dict:
    """
    3 pasadas: ultra (original size) → rápida (2x) → full (11 configs).
    Sale en cuanto score==4. OEM 1 (LSTM only) en todas — ~25% más rápido que OEM 3.
    """
    mejor_datos: dict = {}
    mejor_score = -1

    if es_imagen_apaisada(img_original):
        for img_var in variantes_apaisadas(img_original):
            texto_var = ocr_tesseract_pil(img_var)
            datos_var = extraer_datos(texto_var)
            s_var = _score(datos_var)
            if s_var > mejor_score or (s_var == mejor_score and datos_var.get("banco") and not mejor_datos.get("banco")):
                mejor_score = s_var
                mejor_datos = datos_var
            if mejor_score == 4:
                return _completar_titular_pregunta_vertical(img_original, mejor_datos)

    # Intentos con preprocesamiento OpenCV (estándar + variantes para texto coloreado)
    for preprocess_fn in (opencv_preprocess, opencv_preprocess_colored, opencv_preprocess_white_on_color, opencv_preprocess_soft):
        img_cv = preprocess_fn(img_original)
        texto_cv = pytesseract.image_to_string(img_cv, lang="spa+eng", config="--psm 6 --oem 1")
        datos_cv = extraer_datos(texto_cv)
        s_cv = _score(datos_cv)
        if s_cv > mejor_score or (s_cv == mejor_score and datos_cv.get("banco") and not mejor_datos.get("banco")):
            mejor_score = s_cv
            mejor_datos = datos_cv
        if mejor_score == 4:
            return _completar_titular_pregunta_vertical(img_original, mejor_datos)

    gris_base = img_original.convert("L")
    es_dark = (sum(gris_base.getdata()) / (gris_base.width * gris_base.height)) < 128
    img_base = ImageOps.invert(gris_base) if es_dark else gris_base

    def _probar(configs):
        nonlocal mejor_datos, mejor_score
        for escala, umbral, psm, contraste, nitidez in configs:
            img = img_base.copy()
            if contraste != 1.0:
                img = ImageEnhance.Contrast(img).enhance(contraste)
            if nitidez != 1.0:
                img = ImageEnhance.Sharpness(img).enhance(nitidez)
            img = img.resize((img.width * escala, img.height * escala), Image.LANCZOS)
            if umbral is not None:
                img = img.point(lambda x: 0 if x < umbral else 255, "1")
            texto = pytesseract.image_to_string(img, lang="spa+eng", config=f"--psm {psm} --oem 1")
            datos = extraer_datos(texto)
            s = _score(datos)
            if s > mejor_score or (s == mejor_score and datos.get("banco") and not mejor_datos.get("banco")):
                mejor_score = s
                mejor_datos = datos
            if mejor_score == 4:
                return

    _probar(_CONFIGS_ULTRA)
    if mejor_score < 4:
        _probar(_CONFIGS_RAPIDAS)
    if mejor_score < 4:
        _probar(_CONFIGS_FULL)

    return _completar_titular_pregunta_vertical(img_original, mejor_datos)


def procesar_imagen(ruta: Path) -> dict:
    """Worker: OCR + extracción con reintentos por config. Ejecuta en proceso separado."""
    try:
        img_original = Image.open(ruta)
        datos = _ocr_intentos(img_original)
        datos["_archivo"] = ruta.name
        datos["imagen"] = ruta.name
        return datos
    except Exception as e:
        return {
            "titular": f"ERROR: {e}",
            "banco": "", "CBU": "", "CUIT": "",
            "tipo_cuenta": "", "_archivo": ruta.name, "imagen": ruta.name,
        }


# ──────────────────────────────────────────────
# UTILIDADES
# ──────────────────────────────────────────────
def listar_imagenes(carpeta: Path) -> list[Path]:
    imagenes = [
        f for f in sorted(carpeta.iterdir())
        if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS
    ]
    log.info(f"Encontradas {len(imagenes)} imágenes en {carpeta}")
    return imagenes


def normalizar_titular(titular: str | None) -> str:
    if not titular:
        return ""
    titular = titular.replace(",", " ")
    return " ".join(w.capitalize() for w in titular.split())


def clave_dedup(titular: str) -> str:
    return titular.strip().lower()


def cargar_progreso(ruta_csv: Path) -> tuple[set[str], set[str]]:
    """Lee CSV existente. Devuelve (archivos_ya_procesados, titulares_vistos)."""
    if not ruta_csv.exists():
        return set(), set()
    archivos = set()
    titulares = set()
    errores_previos = 0
    with open(ruta_csv, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            nombre = row.get("imagen", "") or row.get("name", "")
            titular = row.get("titular", "")
            if titular.startswith("ERROR"):
                errores_previos += 1
                continue  # se reintenta
            archivos.add(nombre)
            if titular:
                titulares.add(clave_dedup(titular))
    log.info(f"Resume: {len(archivos)} exitosas saltadas, {errores_previos} errores previos se reintentan")
    return archivos, titulares


def resolver_salida(carpeta_resultados: Path, nombre_base: str = "resultado") -> Path:
    carpeta_resultados.mkdir(parents=True, exist_ok=True)
    n = 1
    while True:
        candidato = carpeta_resultados / f"{nombre_base}{n}.csv"
        if not candidato.exists():
            return candidato
        n += 1


# ──────────────────────────────────────────────
# ORQUESTADOR
# ──────────────────────────────────────────────
def procesar_todas(imagenes: list[Path], salida: Path, workers: int, reanudar: bool):
    ya_procesados, vistos = cargar_progreso(salida) if reanudar else (set(), set())

    imagenes_pendientes = [img for img in imagenes if img.name not in ya_procesados]
    log.info(f"Pendientes: {len(imagenes_pendientes)} imágenes | Workers: {workers}")

    campos = ["imagen", "CBU", "CUIT", "titular", "banco"]
    modo_escritura = "a" if reanudar and salida.exists() else "w"

    errores = 0
    descartados = 0
    procesadas = 0
    total_pendientes = len(imagenes_pendientes)
    prev_pct = 0

    with open(salida, modo_escritura, newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=campos, extrasaction="ignore")
        if modo_escritura == "w":
            writer.writeheader()

        pool = ProcessPoolExecutor(max_workers=workers)
        try:
            futuros = {pool.submit(procesar_imagen, img): img for img in imagenes_pendientes}
            for fut in tqdm(as_completed(futuros), total=len(futuros), desc="Procesando", unit="img"):
                resultado = fut.result()
                titular = resultado.get("titular", "")

                if titular.startswith("ERROR"):
                    errores += 1
                    log.error(f"FALLO: {resultado['_archivo']} — {titular}")
                    writer.writerow({k: resultado.get(k, "") for k in campos})
                    f.flush()
                else:
                    clave = clave_dedup(titular)
                    if clave and clave in vistos:
                        descartados += 1
                        log.info(f"Duplicado descartado: '{titular}' ({resultado['_archivo']})")
                    else:
                        if clave:
                            vistos.add(clave)
                        procesadas += 1
                        writer.writerow({k: resultado.get(k, "") for k in campos})
                        f.flush()

                if total_pendientes > 0:
                    pct_actual = int((procesadas + errores + descartados) / total_pendientes * 100)
                    for hito in (25, 50, 75):
                        if prev_pct < hito <= pct_actual:
                            _beep_progreso(hito)
                    prev_pct = pct_actual
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    _beep_progreso(100)
    total = procesadas + len(ya_procesados)
    log.info(f"\n{'='*50}")
    log.info(f"✓ Procesadas:   {procesadas} nuevas ({total} total)")
    log.info(f"✗ Errores:      {errores}")
    log.info(f"⊘ Duplicados:   {descartados}")
    log.info(f"→ CSV guardado: {salida.resolve()}")
    log.info(f"{'='*50}")


# ──────────────────────────────────────────────
# ENTRY POINT
# ──────────────────────────────────────────────
def main():
    _setup_logging()
    parser = argparse.ArgumentParser(
        description="Extrae datos bancarios de imágenes de transferencia usando Tesseract OCR"
    )
    parser.add_argument("--carpeta", type=Path, required=True,
                        help="Carpeta con las imágenes (.jpg, .png, .webp)")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS,
                        help=f"Procesos paralelos CPU (default: {DEFAULT_WORKERS})")
    parser.add_argument("--reanudar", type=Path, default=None,
                        help="Ruta al CSV de una corrida anterior para continuar desde donde quedó")
    args = parser.parse_args()

    if not args.carpeta.exists():
        print(f"ERROR: La carpeta '{args.carpeta}' no existe.")
        return

    imagenes = listar_imagenes(args.carpeta)
    if not imagenes:
        print(f"No se encontraron imágenes en {args.carpeta}")
        return

    if len(imagenes) > 500:
        resp = input(f"¿Proceder con {len(imagenes)} imágenes? [s/N]: ")
        if resp.lower() not in ("s", "si", "sí", "y", "yes"):
            print("Cancelado.")
            return

    carpeta_resultados = Path(__file__).parent / "resultados"

    if args.reanudar:
        salida = args.reanudar
        reanudar = True
    else:
        salida = resolver_salida(carpeta_resultados)
        reanudar = False

    log.info(f"Salida CSV: {salida}")

    from repair import reparar_csv, postprocesar_csv

    print("\n=== FASE 1: Extracción Tesseract ===")
    inicio = datetime.now()
    procesar_todas(imagenes, salida, args.workers, reanudar)
    duracion = (datetime.now() - inicio).total_seconds()
    log.info(f"Tiempo total: {duracion:.1f}s ({duracion/60:.1f} min) | {len(imagenes)/duracion:.1f} img/s")

    print("\n=== FASE 2: Reparación por campo ===")
    reparar_csv(salida, args.carpeta)

    print("\n=== FASE 3: Post-proceso (filtrar CVU / quitar columna imagen) ===")
    postprocesar_csv(salida)


if __name__ == "__main__":
    main()
