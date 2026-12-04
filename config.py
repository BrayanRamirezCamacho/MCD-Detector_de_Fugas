"""Configuración central del detector de fugas.

Todos los parámetros ajustables viven aquí para poder calibrarlos
después de las pruebas controladas en campo.
"""
from pathlib import Path
from shapely.geometry import Polygon

# --- Sitio monitoreado -------------------------------------------------------
SITIO = "Bosque Memorial Yáñez"

AOI = Polygon([
    (-110.96249271187713, 29.10982829042355),
    (-110.95870689363107, 29.109148638809177),
    (-110.95795491603427, 29.104730793898405),
    (-110.95875850673495, 29.10452754352711),
    (-110.95863717049959, 29.103458547683456),
    (-110.96093724627552, 29.103158204526473),
    (-110.96095087497311, 29.10347575102247),
    (-110.96145967968305, 29.10338048717653),
])

# Margen alrededor del AOI que se descarga (grados). Sirve como contexto
# para normalizar cambios que afectan a toda la escena (lluvia, atmósfera).
MARGEN_GRADOS = 0.003
# Margen (metros) respecto al borde del AOI para aceptar alarmas. Es negativo
# a propósito: los píxeles de 20 m que tocan el borde mezclan banqueta y calle
# (autos, sombras, riego de banquetas) y generaban todas las falsas alarmas del
# histórico. La franja perimetral de 10 m queda sin vigilancia confiable.
MARGEN_ALARMA_M = -10

# --- Datos satelitales ---------------------------------------------------------
STAC_URL = "https://planetarycomputer.microsoft.com/api/stac/v1"
COLECCION = "sentinel-2-l2a"
CRS = "EPSG:32612"          # UTM 12N, cubre Hermosillo
RESOLUCION_M = 10
BANDAS = ["B03", "B04", "B08", "B8A", "B11", "B12", "SCL"]
# Clases SCL que se consideran observación válida:
# 4 vegetación, 5 suelo desnudo, 6 agua (¡una fuga puede verse así!), 7 sin clasificar
SCL_VALIDAS = [4, 5, 6, 7]
NUBOSIDAD_MAX_ESCENA = 80   # % de nubes del tile para siquiera intentar la descarga
FRACCION_VALIDA_MIN = 0.9   # fracción mínima de píxeles despejados dentro del AOI

# --- Detección -----------------------------------------------------------------
VENTANA_BASE = 12           # número de observaciones previas para la línea base
MIN_OBS_BASE = 6            # mínimo de observaciones para poder evaluar un píxel
Z_UMBRAL = 3.5
DELTA_NDMI_MIN = 0.04
MAD_MIN = 0.015             # piso para la dispersión
# Fondo local: el cambio de cada píxel se mide contra la mediana del cambio en
# un vecindario de este tamaño (píxeles de 10 m) dentro del sitio. Así se
# cancelan los cambios que afectan a todo el bosque o a un sector completo.
VECINDARIO_FONDO_PX = 11
# Segunda escala: el NDMI promediado en ventanas de 40 m recupera manchas que
# caen en la esquina entre varios píxeles de 20 m y reparten su señal.
VENTANA_GRUESA_PX = 4
DELTA_NDMI_MIN_GRUESO = 0.025
MIN_PIXELES = 4             # B11 es de 20 m: la unidad mínima real son 2 x 2 píxeles
Z_PIXEL_AISLADO = 99.0      # desactivado: no se aceptan píxeles aislados
# Manchas mayores a esto no se tratan como fuga sino como riego de un sector o
# evento amplio; se registran en la escena para contexto.
AREA_MAX_ALARMA_M2 = 2500
# La caída de brillo (10 m) se reporta como evidencia de apoyo, pero no dispara
# alarmas: en invierno la dominan las sombras de edificios y árboles.
DELTA_OSCURECIMIENTO_MIN = 0.06
DIST_PERSISTENCIA_M = 30    # distancia para considerar que dos detecciones son la misma fuga

# --- Lluvia y calidad de escena ----------------------------------------------------
# El suelo se seca de forma desigual después de llover y deja manchas húmedas
# que parecen fugas, así que se suspende la detección unos días.
LLUVIA_DIAS_PREVIOS = 5
LLUVIA_UMBRAL_MM = 2.0
LLUVIA_DIAS_LARGO = 10
LLUVIA_UMBRAL_LARGO_MM = 20.0
# Si el brillo general de la ciudad alrededor del sitio cambia más que esto
# respecto a su línea base, la escena probablemente tiene bruma o nubes no
# detectadas y se descarta.
DESVIO_BRILLO_MAX = 0.20

# --- Rutas ---------------------------------------------------------------------
BASE = Path(__file__).parent
DATA = BASE / "data"
CUBO = DATA / "cubo.nc"
ANOMALIAS = DATA / "anomalias.nc"
DB = DATA / "fugas.db"
