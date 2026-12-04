"""Detección de aparición de agua por cambio respecto a una línea base por píxel.

Dos señales complementarias:
  humedad        NDMI = (B8A − B11) / (B8A + B11). El suelo mojado absorbe en el
                 infrarrojo de onda corta y el NDMI sube. B11 es nativa de 20 m.
  oscurecimiento caída del brillo en B03, B04 y B08 (10 m nativos). El suelo
                 mojado se ve más oscuro; ayuda con manchas pequeñas.

Para cada fecha se compara contra la mediana de las observaciones previas del
mismo píxel (z-score robusto con MAD) después de restar el cambio común a toda
la ventana, que absorbe efectos atmosféricos o de lluvia generalizada.
"""
import hashlib
import json
import logging
import warnings
from datetime import date, timedelta

import numpy as np
import requests
import xarray as xr
from pyproj import Transformer
from rasterio import features
from rasterio.transform import from_origin
from scipy import ndimage
from shapely.geometry import Point, box, mapping
from shapely.ops import transform as sh_transform, unary_union

import config
import storage

log = logging.getLogger(__name__)
A_UTM = Transformer.from_crs("EPSG:4326", config.CRS, always_xy=True).transform
A_GEO = Transformer.from_crs(config.CRS, "EPSG:4326", always_xy=True).transform

# Factor de reflectancia de un píxel completamente mojado respecto a seco.
# Valores aproximados de la literatura de suelos áridos; sirven solo para
# simular fugas y deben recalibrarse con la prueba controlada en campo.
FACTOR_MOJADO = {"B03": 0.75, "B04": 0.75, "B08": 0.80, "B8A": 0.80, "B11": 0.55, "B12": 0.50}
BANDAS_20M = {"B8A", "B11", "B12"}


# --- Geometría -----------------------------------------------------------------
def malla(cubo):
    x, y = cubo.x.values, cubo.y.values
    res = abs(x[1] - x[0])
    transform = from_origin(x.min() - res / 2, y.max() + res / 2, res, res)
    return transform, res


def mascara_aoi(cubo, margen_m=0.0):
    transform, _ = malla(cubo)
    geom = sh_transform(A_UTM, config.AOI).buffer(margen_m)
    m = features.geometry_mask([mapping(geom)], out_shape=(cubo.sizes["y"], cubo.sizes["x"]),
                               transform=transform, invert=True)
    # La malla se construyó con y descendente; si el cubo viene ascendente, se invierte.
    return m if cubo.y.values[0] > cubo.y.values[-1] else m[::-1]


# --- Lluvia --------------------------------------------------------------------
def lluvia_diaria(inicio: date, fin: date) -> dict:
    """Precipitación diaria (mm) en el sitio. Usa el archivo histórico de
    Open-Meteo y completa los días recientes con su endpoint de pronóstico."""
    lon, lat = config.AOI.centroid.x, config.AOI.centroid.y
    comunes = dict(latitude=lat, longitude=lon, daily="precipitation_sum", timezone="America/Hermosillo")
    datos = {}
    try:
        r = requests.get("https://archive-api.open-meteo.com/v1/archive", timeout=30,
                         params=comunes | dict(start_date=inicio.isoformat(), end_date=fin.isoformat()))
        r.raise_for_status()
        d = r.json()["daily"]
        datos.update({t: v for t, v in zip(d["time"], d["precipitation_sum"]) if v is not None})
    except Exception as e:  # sin red: se continúa sin filtro de lluvia y se avisa
        log.warning("No se pudo consultar el histórico de lluvia: %s", e)
    try:
        r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=30,
                         params=comunes | dict(past_days=92, forecast_days=1))
        r.raise_for_status()
        d = r.json()["daily"]
        for t, v in zip(d["time"], d["precipitation_sum"]):
            if v is not None and t not in datos:
                datos[t] = v
    except Exception as e:
        log.warning("No se pudo consultar la lluvia reciente: %s", e)
    return datos


def lluvia_previa(lluvia: dict, dia: date, n_dias: int) -> float | None:
    dias = [(dia - timedelta(days=k)).isoformat() for k in range(n_dias + 1)]
    valores = [lluvia[d] for d in dias if d in lluvia]
    return float(sum(valores)) if valores else None


def hay_lluvia(lluvia: dict, dia: date):
    corta = lluvia_previa(lluvia, dia, config.LLUVIA_DIAS_PREVIOS)
    larga = lluvia_previa(lluvia, dia, config.LLUVIA_DIAS_LARGO)
    mojado = ((corta or 0) >= config.LLUVIA_UMBRAL_MM) or ((larga or 0) >= config.LLUVIA_UMBRAL_LARGO_MM)
    return mojado, corta


# --- Simulación de fugas (para demostración y para planear pruebas de campo) --
def fraccion_mojada(cubo, lat, lon, area_m2):
    """Fracción de cada píxel de 10 m cubierta por una mancha circular, y su
    equivalente en la malla nativa de 20 m (las bandas SWIR son de 20 m)."""
    cx, cy = A_UTM(lon, lat)
    radio = np.sqrt(area_m2 / np.pi)
    _, res = malla(cubo)
    sub = (np.arange(10) + 0.5) / 10 * res - res / 2
    X, Y = np.meshgrid(cubo.x.values, cubo.y.values)
    f10 = np.zeros(X.shape)
    for dx in sub:
        for dy in sub:
            f10 += ((X + dx - cx) ** 2 + (Y + dy - cy) ** 2) <= radio ** 2
    f10 /= sub.size ** 2
    # Bloques de 20 m alineados con la malla nativa de Sentinel-2
    bx = np.floor((X - res / 2) / 20).astype(int)
    by = np.floor((Y - res / 2) / 20).astype(int)
    claves = bx * 100000 + by
    f20 = np.zeros_like(f10)
    for k in np.unique(claves[f10 > 0]):
        sel = claves == k
        f20[sel] = f10[sel].sum() / 4.0
    return f10, f20


def aplicar_simulaciones(cubo, sims):
    if not sims:
        return cubo
    cubo = cubo.copy(deep=True)
    fechas = cubo.time.values.astype("datetime64[D]").astype(str)
    for s in sims:
        f10, f20 = fraccion_mojada(cubo, s["lat"], s["lon"], s["area_m2"])
        activo = (fechas >= s["desde"]) & ((fechas <= s["hasta"]) if s["hasta"] else True)
        for b, k in FACTOR_MOJADO.items():
            f = f20 if b in BANDAS_20M else f10
            factor = 1 - f * (1 - k)
            arr = cubo[b].values
            arr[activo] = arr[activo] * factor
            cubo[b].values = arr
        log.info("Simulación aplicada en %d fechas (%.0f m² en %.5f, %.5f)",
                 activo.sum(), s["area_m2"], s["lat"], s["lon"])
    return cubo


def es_simulada(lat, lon, sims):
    p = Point(A_UTM(lon, lat))
    for s in sims:
        c = Point(A_UTM(s["lon"], s["lat"]))
        if p.distance(c) <= np.sqrt(s["area_m2"] / np.pi) + 25:
            return True
    return False


# --- Detección -----------------------------------------------------------------
def _mediana_mad(pila):
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        n = np.sum(~np.isnan(pila), axis=0)
        med = np.nanmedian(pila, axis=0)
        mad = 1.4826 * np.nanmedian(np.abs(pila - med), axis=0)
    return med, mad, n


def _suavizar(stack, k):
    """Promedio espacial que ignora píxeles sin dato (ventana k x k)."""
    valido = ~np.isnan(stack)
    num = ndimage.uniform_filter(np.where(valido, stack, 0.0), size=(1, k, k), mode="constant")
    den = ndimage.uniform_filter(valido.astype(float), size=(1, k, k), mode="constant")
    with np.errstate(all="ignore"):
        return np.where(den >= 0.75, num / den, np.nan)


def _fondo_local(delta, dentro):
    """Mediana del cambio en el vecindario de cada píxel, solo con píxeles del sitio."""
    k = config.VECINDARIO_FONDO_PX
    d = np.pad(np.where(dentro, delta, np.nan), k // 2, constant_values=np.nan)
    ventanas = np.lib.stride_tricks.sliding_window_view(d, (k, k))
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmedian(ventanas, axis=(-2, -1))


def _grupos(candidato, z, delta, senal_h, senal_o, transform, res):
    etiquetas, n = ndimage.label(candidato, structure=np.ones((3, 3)))
    grupos = []
    for k in range(1, n + 1):
        sel = etiquetas == k
        npix = int(sel.sum())
        zmax = float(np.nanmax(z[sel]))
        if npix < config.MIN_PIXELES and zmax < config.Z_PIXEL_AISLADO:
            continue
        filas, cols = np.nonzero(sel)
        pesos = np.clip(z[sel], 0.1, None)
        xs = transform.c + (cols + 0.5) * res
        ys = transform.f - (filas + 0.5) * res
        cx, cy = np.average(xs, weights=pesos), np.average(ys, weights=pesos)
        poligono = unary_union([box(x - res / 2, y - res / 2, x + res / 2, y + res / 2) for x, y in zip(xs, ys)])
        lon, lat = A_GEO(cx, cy)
        h, o = bool(senal_h[sel].any()), bool(senal_o[sel].any())
        grupos.append(dict(
            x=cx, y=cy, lat=lat, lon=lon, area_m2=npix * res * res, z_max=zmax,
            delta_ndmi=float(np.nanmax(delta[sel])),
            senal="humedad y oscurecimiento" if h and o else "humedad",
            geojson=json.dumps(mapping(sh_transform(A_GEO, poligono))),
        ))
    return grupos


def detectar():
    cubo = xr.open_dataset(config.CUBO).load()
    cubo.close()
    cubo = cubo.assign_coords(time=cubo.time.values.astype("datetime64[D]").astype("datetime64[ns]"))
    if cubo.y.values[0] < cubo.y.values[-1]:
        cubo = cubo.sortby("y", ascending=False)
    transform, res = malla(cubo)

    with storage.conectar() as con:
        sims = storage.simulaciones_activas(con)
    cubo = aplicar_simulaciones(cubo, sims)

    eps = 1e-6
    ndmi = ((cubo.B8A - cubo.B11) / (cubo.B8A + cubo.B11 + eps)).values
    brillo = ((cubo.B03 + cubo.B04 + cubo.B08) / 3).values
    valido = np.isin(cubo.SCL.values, config.SCL_VALIDAS) & ~np.isnan(ndmi) & ~np.isnan(brillo)
    ndmi = np.where(valido, ndmi, np.nan)
    brillo = np.where(valido, brillo, np.nan)

    ndmi_g = _suavizar(ndmi, config.VENTANA_GRUESA_PX)
    en_aoi = mascara_aoi(cubo)
    en_zona_alarma = mascara_aoi(cubo, config.MARGEN_ALARMA_M)
    fechas = [np.datetime64(t, "D").astype(date) for t in cubo.time.values]
    lluvia = lluvia_diaria(fechas[0] - timedelta(days=7), fechas[-1])

    T, H, W = ndmi.shape
    z_h = np.full((T, H, W), np.nan, "float32")
    z_o = np.full((T, H, W), np.nan, "float32")
    marcado = np.zeros((T, H, W), bool)
    usable = []          # índices de escenas que sirven como línea base
    alarmas = []
    escenas = []

    for t, dia in enumerate(fechas):
        frac = float(valido[t][en_aoi].mean())
        mojado, mm = hay_lluvia(lluvia, dia)
        reg = dict(fecha=dia.isoformat(), plataforma=str(cubo.plataforma.values[t]),
                   fraccion_valida=round(frac, 3), lluvia_mm=mm, n_candidatos=0,
                   ndmi_medio=float(np.nanmean(ndmi[t][en_aoi])) if frac > 0 else None)

        if frac < config.FRACCION_VALIDA_MIN:
            escenas.append(reg | dict(estado="nublada"))
            continue
        if mojado:
            escenas.append(reg | dict(estado="lluvia"))
            continue

        previas = usable[-config.VENTANA_BASE:]
        if len(previas) < config.MIN_OBS_BASE:
            usable.append(t)
            escenas.append(reg | dict(estado="sin_base"))
            continue

        # Línea base sin los píxeles que ya estaban marcados como anómalos,
        # para que una fuga larga no se vuelva "normal".
        base_h = np.where(marcado[previas], np.nan, ndmi[previas])
        base_b = np.where(marcado[previas], np.nan, brillo[previas])
        med_h, mad_h, n_h = _mediana_mad(base_h)
        med_g, mad_g, _ = _mediana_mad(np.where(marcado[previas], np.nan, ndmi_g[previas]))
        med_b, mad_b, _ = _mediana_mad(base_b)

        with np.errstate(all="ignore"):
            desvio = abs(float(np.nanmedian((brillo[t] / med_b)[~en_zona_alarma])) - 1)
        if desvio > config.DESVIO_BRILLO_MAX:
            escenas.append(reg | dict(estado="bruma"))
            continue

        with np.errstate(all="ignore"):
            delta = ndmi[t] - med_h
            delta = delta - _fondo_local(delta, en_zona_alarma)   # cambio respecto al entorno
            zh = delta / np.maximum(mad_h, config.MAD_MIN)
            delta_g = ndmi_g[t] - med_g
            delta_g = delta_g - _fondo_local(delta_g, en_zona_alarma)
            zg = delta_g / np.maximum(mad_g, config.MAD_MIN / 2)

            razon = brillo[t] / med_b
            razon = razon / _fondo_local(razon, en_zona_alarma)
            oscuro = 1 - razon
            zo = oscuro / np.maximum(mad_b / med_b, 0.01)

        evaluable = (n_h >= config.MIN_OBS_BASE) & en_zona_alarma
        senal_h = evaluable & (zh >= config.Z_UMBRAL) & (delta >= config.DELTA_NDMI_MIN)
        senal_o = evaluable & (zo >= config.Z_UMBRAL) & (oscuro >= config.DELTA_OSCURECIMIENTO_MIN)
        senal_g = evaluable & (zg >= config.Z_UMBRAL) & (delta_g >= config.DELTA_NDMI_MIN_GRUESO)
        candidato = senal_h | senal_g
        z_h[t], z_o[t] = np.fmax(zh, zg), zo

        z_comb = np.fmax(np.where(senal_h, zh, np.nan), np.where(senal_g, zg, np.nan))
        grupos = _grupos(candidato, z_comb, np.fmax(delta, delta_g), candidato, senal_o, transform, res)
        amplios = [g for g in grupos if g["area_m2"] > config.AREA_MAX_ALARMA_M2]
        grupos = [g for g in grupos if g["area_m2"] <= config.AREA_MAX_ALARMA_M2]
        # Solo los píxeles de grupos aceptados se excluyen de líneas base futuras
        marcado[t] = candidato
        reg["n_candidatos"] = len(grupos)
        reg["area_amplia_m2"] = float(sum(g["area_m2"] for g in amplios))
        escenas.append(reg | dict(estado="ok"))

        recientes = {fechas[i].isoformat() for i in usable[-3:]}
        for g in grupos:
            previa = next((a for a in alarmas if a["ultima_imagen"] in recientes
                           and np.hypot(a["_x"] - g["x"], a["_y"] - g["y"]) <= config.DIST_PERSISTENCIA_M), None)
            if previa:
                previa.update(ultima_imagen=dia.isoformat(), n_escenas=previa["n_escenas"] + 1,
                              estado="confirmada", z_max=max(previa["z_max"], g["z_max"]),
                              area_m2=max(previa["area_m2"], g["area_m2"]),
                              delta_ndmi=max(previa["delta_ndmi"], g["delta_ndmi"]))
                if g["senal"] != previa["senal"]:
                    previa["senal"] = "humedad y oscurecimiento"
            else:
                clave = f"{dia.isoformat()}_{g['lat']:.4f}_{g['lon']:.4f}"
                alarmas.append(dict(
                    id=hashlib.sha1(clave.encode()).hexdigest()[:10],
                    lat=g["lat"], lon=g["lon"], geojson=g["geojson"],
                    fecha_imagen=dia.isoformat(), ultima_imagen=dia.isoformat(), n_escenas=1,
                    area_m2=g["area_m2"], z_max=g["z_max"], delta_ndmi=g["delta_ndmi"],
                    senal=g["senal"], estado="sospecha",
                    simulada=int(es_simulada(g["lat"], g["lon"], sims)),
                    _x=g["x"], _y=g["y"],
                ))
        usable.append(t)

    with storage.conectar() as con:
        for e in escenas:
            storage.guardar_escena(con, **e)
        for a in alarmas:
            storage.guardar_alarma(con, {k: v for k, v in a.items() if not k.startswith("_")})
        # Alarmas automáticas que ya no se reproducen (p. ej. se borró una simulación)
        ids = [a["id"] for a in alarmas] or [""]
        con.execute(f"DELETE FROM alarmas WHERE estado IN ('sospecha', 'confirmada') "
                    f"AND id NOT IN ({','.join('?' * len(ids))})", ids)

    xr.Dataset(
        {"z_humedad": (("time", "y", "x"), z_h), "z_oscurecimiento": (("time", "y", "x"), z_o),
         "candidato": (("time", "y", "x"), marcado.astype("uint8")),
         "ndmi": (("time", "y", "x"), ndmi.astype("float32"))},
        coords={"time": cubo.time.values, "y": cubo.y.values, "x": cubo.x.values},
        attrs={"crs": config.CRS},
    ).to_netcdf(config.ANOMALIAS, engine="netcdf4")

    ok = sum(e["estado"] == "ok" for e in escenas)
    log.info("%d escenas evaluadas, %d alarmas", ok, len(alarmas))
    return escenas, alarmas
