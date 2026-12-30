# FEATURE-MAP

Mapa de funcionalidades existentes en la consola y en la web de OCR-MultiPhase.

| FEATURE | ROUTE |
|---|---|
| LEVANTAR WEB | `python app.py` > http://localhost:5000 |
| VER INICIO | "/" |
| SUBIR ARCHIVO | "/" > Botón "subir archivo ▾" > Opción "ZIP / imágenes sueltas" (archivos de más de 20 MB por partes de 20 MB, sin tope de 100 MB) |
| SUBIR CARPETA | "/" > Botón "subir archivo ▾" > Opción "Carpeta (upload)" |
| VER CSV | "/" > Botón "Ver CSV" |
| DESCARGAR EXCEL | "/" > Botón "↓ Descargar Excel" |
| DESCARGAR CSV | "/" > Botón "↓ Descargar CSV" |
| REINICIAR PROCESO | "/" > Botón "↺" (title "Reiniciar terminal y resultados") |
| DETENER PROCESO | "/" > Botón "detener" |
| VER HISTORIAL | "/" > Menú "HISTORIAL" |
| VER ARCHIVO DEL HISTORIAL | "/" > Menú "HISTORIAL" > Botón "📄 Ver" |
| DESCARGAR ARCHIVO DEL HISTORIAL | "/" > Menú "HISTORIAL" > Botón "↓ Excel" o "↓ CSV" |
| VERIFICAR CSV EN WEB | "/" > Menú "CHECK" > "Seleccionar CSV" > Botón "Analizar" (acepta CSV con o sin BOM, los que guarda Excel) |
| DESCARGAR ARCHIVO RECIENTE | Sidebar > "Ultimos archivos" > enlace "↓" |
| EXTRAER DATOS (RAPIDO) | `python extract.py --carpeta ./imagenes` (opcional `--workers N`) |
| EXTRAER CON EXTRACTOR BASE | `python extractor_transferencias.py --carpeta ./imagenes` (opcional `--workers N`) |
| REANUDAR EXTRACCION | `python extractor_transferencias.py --carpeta ./imagenes --reanudar resultados/resultado1.csv` |
| REPARAR CAMPOS VACIOS | `python repair.py --csv resultados/resultado1.csv --carpeta ./imagenes` |
| COMPLETAR CAMPOS (CALIDAD MAXIMA) | `python fulfill.py --csv resultados/resultado1.csv --carpeta ./imagenes` (opcional `--workers N`) |
| COMPLETAR CAMPOS CON GPT VISION | `python panic_fulfill.py --csv resultados_finales/resultado_final1.csv --carpeta ./batch2` (requiere `OPENAI_API_KEY`) |
| VERIFICAR CALIDAD CSV | `python check.py resultados/resultado1.csv` |
| BENCHMARK DE MOTORES | `python benchmark_ocr.py` (tecla S para saltear el motor actual) |
| LEER PANTALLA "¿LE QUERÉS TRANSFERIR A NOMBRE?" | Consola: `python extract.py --carpeta ./imagenes` > Web: "/" > Botón "subir archivo ▾" > Opción "ZIP / imágenes sueltas" |
| LEER RECORTE SIN ETIQUETA DE TITULAR CON CBU | Consola: `python extract.py --carpeta ./imagenes` > Web: "/" > Botón "subir archivo ▾" > Opción "ZIP / imágenes sueltas" |
| LEER FOTO DE PANTALLA CON CBU/CVU | Consola: `python extract.py --carpeta ./imagenes` > Web: "/" > Botón "subir archivo ▾" > Opción "ZIP / imágenes sueltas" |
| LEER RECORTE SIN ETIQUETA DE TITULAR CON CVU | Consola: `python extract.py --carpeta ./imagenes` (CBU "N/A" y la fila CVU se quita del CSV final; queda en resultados/resultado1_full.csv) > Web: "/" > Botón "subir archivo ▾" > Opción "ZIP / imágenes sueltas" (quita la fila del CSV final y la conserva en benchmark_results/tesseract_full.csv) |
