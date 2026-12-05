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

## Ejecución reproducible

### Requisitos

- Docker Engine con Docker Compose v2 (Docker Desktop en Windows o macOS).
- Conexión a internet: el pipeline descarga imágenes de Microsoft Planetary Computer
  y precipitación de Open-Meteo. Ninguna de las dos fuentes pide cuenta ni credenciales.
- Unos 3 GB libres en disco para imágenes base, la imagen del sistema y los volúmenes.

### Arranque desde un clon limpio

```bash
git clone https://github.com/BrayanRamirezCamacho/MCD-Detector_de_Fugas.git
cd MCD-Detector_de_Fugas
docker compose up --build
```

No hace falta crear `.env`: `compose.yaml` trae valores por defecto para desarrollo local.
Para cambiarlos, `cp .env.example .env` y edita los valores **antes** del primer arranque
(la contraseña de PostgreSQL queda fijada en el volumen la primera vez).

Compose levanta tres servicios en este orden:

| Servicio | Qué hace | Termina cuando |
|---|---|---|
| `db` | PostgreSQL 17 con PostGIS 3.5. **Todavía no lo usa el pipeline** (la migración desde SQLite es el siguiente bloque) | Sigue corriendo |
| `pipeline` | Descarga las escenas Sentinel-2 que faltan, consulta la lluvia y recalcula la detección | Termina al acabar la corrida (código de salida 0) |
| `dashboard` | Streamlit en <http://localhost:8501>. Arranca solo si el pipeline terminó con éxito | Sigue corriendo |

La primera corrida descarga `PIPELINE_HISTORY_DAYS` días de historia (540 por defecto) y
tarda varios minutos (ver tiempos medidos abajo); el dashboard no aparece hasta que termine.
Las siguientes corridas solo descargan las escenas nuevas.

Tiempos medidos el 5 dic 2026 en el entorno de pruebas (desde un clon limpio, sin caché
de Docker ni volúmenes): construcción de la imagen ~1 min; primera corrida del pipeline con
540 días, 7 min 16 s (115 fechas, 229 items STAC); `docker compose up --build` completo hasta
que arranca el dashboard, 8 min 29 s; corrida siguiente sin escenas nuevas, ~10 s.

> **Lluvia (Open-Meteo).** Si Open-Meteo no responde (por ejemplo, 429 por límite diario de
> solicitudes), el pipeline registra un `WARNING` y **continúa sin filtro de lluvia**, lo que
> produce alarmas espurias después de lluvias. Revisa `docker compose logs pipeline`. Corregir
> este comportamiento está planeado para el bloque de manejo de fallos.

### Comandos habituales

```bash
docker compose up --build -d                 # todo en segundo plano
docker compose logs -f pipeline              # seguir la corrida del pipeline
docker compose ps -a                         # estado de los servicios (pipeline: Exited (0) = éxito)
docker compose run --rm pipeline             # nueva corrida incremental (datos nuevos + detección)
docker compose run --rm pipeline python run_pipeline.py --solo-deteccion   # recalcular sin descargar
docker compose run --rm pipeline python evaluar_sensibilidad.py            # prueba de sensibilidad (~8 min)
docker compose exec db psql -U fugas -d fugas -c "SELECT postgis_full_version();"
docker compose down                          # detener, conservando los datos
docker compose down -v                       # detener y BORRAR los volúmenes (empezar de cero)
```

### Volúmenes persistentes

| Volumen | Montado en | Contenido |
|---|---|---|
| `app_data` | `/app/data` (pipeline y dashboard) | `cubo.nc` (bandas Sentinel-2), `anomalias.nc` (índices y z-scores), `fugas.db` (SQLite temporal), `sensibilidad.csv` |
| `pg_data` | `/var/lib/postgresql/data` (db) | Datos de PostgreSQL |

Los datos sobreviven a `docker compose down` y a reconstrucciones de la imagen; solo
`docker compose down -v` los borra. Para copiar un archivo del volumen a tu máquina:
`docker compose cp dashboard:/app/data/fugas.db ./fugas.db`.

### Desarrollo local sin Docker (opcional)

```bash
uv sync                                   # crea .venv con las versiones exactas de uv.lock
uv run python run_pipeline.py --historia 540
uv run streamlit run app.py
```

En Windows y macOS, `rasterio` y `netCDF4` se instalan desde wheels que ya incluyen GDAL y
HDF5. En Linux, el wheel de `rasterio` necesita la biblioteca de sistema `libexpat1`.

### Dependencias

- `pyproject.toml` declara las dependencias directas con versiones mínimas.
- `uv.lock` fija todas las versiones, incluidas las transitivas. Se genera con `uv lock`;
  no se edita a mano.
- `exclude-newer` en `pyproject.toml` limita la resolución a paquetes publicados antes del
  25 oct 2026, fecha en que se validó el prototipo. Para actualizar dependencias a propósito:
  mover esa fecha, ejecutar `uv lock` y volver a validar.
- La imagen instala con `uv sync --locked`, que falla si `uv.lock` no corresponde a `pyproject.toml`.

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
| `pyproject.toml` | Dependencias directas y configuración de uv (Python 3.12) |
| `uv.lock` | Versiones exactas de todas las dependencias (generado por `uv lock`) |
| `Dockerfile` | Imagen única del sistema (pipeline y dashboard) |
| `compose.yaml` | Servicios `db`, `pipeline` y `dashboard`, y volúmenes persistentes |
| `.env.example` | Variables configurables, sin credenciales reales |
| `.dockerignore` | Archivos excluidos de la imagen (datos, secretos, entornos locales) |
