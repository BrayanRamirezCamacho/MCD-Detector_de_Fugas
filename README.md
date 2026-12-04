# Detector de fugas por satélite: Bosque Memorial Yáñez

Prototipo (MVP) de Caminantes del Desierto para detectar fugas de riego en
bosques urbanos con imágenes Sentinel-2 gratuitas, sin sensores en campo.

## Cómo funciona

1. **Ingesta** (`ingest.py`): descarga de Microsoft Planetary Computer la ventana de
   ~1 km alrededor del sitio en cada pasada de Sentinel-2A, 2B o 2C (cada 2 a 5 días).
   Corrige el desplazamiento radiométrico de 2022 y fusiona los dos tiles que cubren el sitio.
2. **Detección** (`detect.py`): para cada imagen despejada compara la humedad (NDMI) de cada
   punto contra su propia historia y contra su entorno inmediato. Una fuga es un cambio
   local, más húmedo que sus vecinos, que persiste en varias pasadas.
3. **Dashboard** (`app.py`): mapa con las anomalías, alarmas con ubicación y fecha,
   botones para marcarlas como atendidas o descartadas, y un simulador de fugas.

## Uso

```bash
pip install -r requirements.txt
python run_pipeline.py              # actualiza datos y detecta (lo que corre el cron)
streamlit run app.py                # dashboard en http://localhost:8501
python evaluar_sensibilidad.py      # mide el área mínima detectable (~5 min)
```

La carpeta `data/` ya trae 17 meses de historia procesada (mayo 2025 a octubre 2026),
así que el dashboard abre de inmediato. Si se borra, la primera corrida tarda ~15 minutos.

Para operación continua, `.github/workflows/pipeline.yml` corre el pipeline cada 6 horas
en GitHub Actions y guarda los resultados; el dashboard puede publicarse gratis en
Streamlit Community Cloud apuntando al mismo repositorio.

## Resultados sobre el histórico real

**Qué tamaño de fuga detecta.** Fugas simuladas sobre las imágenes reales, en 10 puntos
del bosque y tres épocas del año:

| Área mojada | Detectadas |
|---|---|
| 100 m² | casi ninguna |
| 200 m² | ~1 de cada 5 |
| 300 m² | ~2 de cada 3 |
| 400 m² o más | casi todas, en general desde la primera pasada útil |

El límite viene de la banda SWIR (B11), que tiene píxeles de 20 m. El sistema sirve para
rupturas de línea, conectores sueltos y fugas que encharcan; no para goteros individuales.
Estos números salen de un modelo de suelo mojado tomado de la literatura y deben
confirmarse con una prueba controlada en campo (ver abajo).

**Falsas alarmas.** Una sola alarma en 17 meses (ver siguiente punto). La primera versión
generaba 358; se eliminaron identificando tres causas: sombras de edificios en invierno,
humedecimiento general tras las lluvias y riego por sectores completos.

**Alarma a verificar.** Del 30 oct al 1 dic 2025, al sur del sitio (29.10353, −110.95909),
confirmada en 5 pasadas. Apareció dos semanas después de una tormenta de 89 mm y coincide
con un brote fuerte de vegetación en ese punto. Puede ser maleza tras la lluvia o una fuga
sostenida. **Si las brigadas tienen registro de una fuga o reparación ahí en esas fechas,
es la mejor evidencia posible para el pitch.**

## Limitaciones conocidas

- **Lluvia y nubes.** Se suspende la detección hasta 5 días después de llover (10 días tras
  tormentas fuertes), porque el suelo se seca de forma desigual y deja manchas que parecen
  fugas. En monzón esto deja huecos largos: en 2025 hubo 75 días sin imágenes evaluables
  entre agosto y octubre. Sentinel-1 (radar) resolvería esto en una fase 2.
- **Franja perimetral.** Los 10 m junto a las calles no se vigilan: ahí los píxeles mezclan
  banqueta y sitio, y generaban todas las falsas alarmas del histórico.
- **Latencia.** La detección ocurre con la primera pasada despejada después de que inicia la
  fuga: típicamente 2 a 5 días, más en temporada de lluvias.

## Siguientes pasos sugeridos

1. **Prueba controlada**: liberar agua en áreas conocidas (100, 200 y 400 m²) un día antes de
   una pasada de Sentinel-2 y medir la detección real. Con eso se recalibran los factores de
   `FACTOR_MOJADO` en `detect.py`.
2. **Validación con registros de campo** de fugas pasadas (fecha y ubicación aproximada).
3. Usar el NDVI para distinguir automáticamente vegetación nueva de suelo mojado.
4. Notificaciones por WhatsApp o correo, y más sitios (el código ya está parametrizado en `config.py`).
5. Sensores de presión o flujo en líneas principales, si la fase satelital resulta viable.

## Archivos

| Archivo | Función |
|---|---|
| `config.py` | Polígono del sitio y todos los umbrales calibrables |
| `ingest.py` | Descarga incremental de Sentinel-2 |
| `detect.py` | Detección, filtros de lluvia y bruma, simulación de fugas |
| `storage.py` | Base de datos SQLite (escenas, alarmas, simulaciones) |
| `run_pipeline.py` | Punto de entrada del pipeline |
| `app.py` | Dashboard en Streamlit |
| `evaluar_sensibilidad.py` | Prueba de área mínima detectable |
