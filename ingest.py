"""Ingesta incremental de Sentinel-2 L2A desde Microsoft Planetary Computer.

Descarga solo la ventana alrededor del sitio (unos 100 x 90 píxeles), corrige
el desplazamiento radiométrico y guarda reflectancias en un cubo NetCDF
(tiempo, y, x). Cada corrida agrega únicamente las fechas nuevas.
"""
import logging
import os
from datetime import date, timedelta

import numpy as np
import odc.stac
import planetary_computer
import pystac_client
import rasterio
import xarray as xr
from shapely.geometry import mapping

import config

log = logging.getLogger(__name__)
BANDAS_REFLECTANCIA = [b for b in config.BANDAS if b != "SCL"]


def _entorno_gdal():
    """Opciones de GDAL para leer COGs remotos de forma eficiente."""
    opciones = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_MAX_RETRY=3, GDAL_HTTP_RETRY_DELAY=2)
    ca = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
    if ca:
        opciones["CURL_CA_BUNDLE"] = ca
    if os.environ.get("FUGAS_SSL_INSEGURO") == "1":  # solo para redes con proxy que intercepta TLS
        opciones["GDAL_HTTP_UNSAFESSL"] = "YES"
    return rasterio.Env(**opciones)


def buscar_items(inicio: date, fin: date):
    catalogo = pystac_client.Client.open(config.STAC_URL, modifier=planetary_computer.sign_inplace)
    busqueda = catalogo.search(
        collections=[config.COLECCION],
        intersects=mapping(config.AOI),
        datetime=f"{inicio.isoformat()}/{fin.isoformat()}",
        query={"eo:cloud_cover": {"lt": config.NUBOSIDAD_MAX_ESCENA}},
    )
    return list(busqueda.items())


def _desplazamiento(item) -> float:
    """Desde la línea base de procesamiento 04.00 (enero 2022) los números
    digitales llevan un desplazamiento de +1000 que hay que restar."""
    linea_base = float(item.properties.get("s2:processing_baseline", "0") or 0)
    return -1000.0 if linea_base >= 4.0 else 0.0


def descargar(items) -> xr.Dataset | None:
    if not items:
        return None
    bbox = config.AOI.buffer(config.MARGEN_GRADOS).bounds
    ds = odc.stac.load(
        items, bands=config.BANDAS, bbox=bbox, crs=config.CRS,
        resolution=config.RESOLUCION_M, groupby="solar_day", chunks={},
    )
    with _entorno_gdal():
        ds = ds.compute(scheduler="threads")
    # odc-stac entrega la hora de adquisición (p. ej. 17:59:09). El cubo usa el
    # día solar a medianoche. Se normaliza el Dataset de origen ANTES de armar la
    # salida: si solo se normalizara la coordenada de `salida`, xarray alinearía
    # las bandas por etiqueta de tiempo, ninguna coincidiría y todo quedaría en NaN.
    ds = ds.assign_coords(time=ds.time.values.astype("datetime64[D]").astype("datetime64[ns]"))

    # Metadatos por día (el sitio cae entre dos tiles; groupby los fusiona)
    por_dia = {}
    for it in items:
        por_dia.setdefault(it.datetime.date().isoformat(), it)
    dias = [str(t)[:10] for t in ds.time.values]
    offsets = np.array([_desplazamiento(por_dia[d]) for d in dias], dtype="float32")
    plataformas = [por_dia[d].properties.get("platform", "") for d in dias]

    salida = xr.Dataset(coords={"time": ds.time.values,
                                "y": ds.y.values, "x": ds.x.values})
    for b in BANDAS_REFLECTANCIA:
        dn = ds[b].astype("float32")
        refl = (dn + offsets[:, None, None]) / 10000.0
        salida[b] = refl.where(dn > 0).clip(0, 1.5)
    salida["SCL"] = ds["SCL"].astype("uint8")
    salida["plataforma"] = ("time", np.array(plataformas, dtype=object).astype(str))
    salida.attrs["crs"] = config.CRS
    return salida


def _guardar(cubo):
    config.DATA.mkdir(exist_ok=True)
    tmp = config.CUBO.with_suffix(".tmp.nc")
    cubo.to_netcdf(tmp, engine="netcdf4")
    tmp.replace(config.CUBO)


def actualizar_cubo(dias_inicio: int = 365, solape_dias: int = 10, bloque_dias: int = 60) -> xr.Dataset:
    """Agrega al cubo las escenas nuevas. En la primera corrida descarga
    `dias_inicio` días de historia para construir la línea base. Descarga por
    bloques y guarda tras cada uno, así una corrida interrumpida se reanuda."""
    hoy = date.today()
    cubo = xr.open_dataset(config.CUBO).load() if config.CUBO.exists() else None
    if cubo is not None:
        cubo.close()

    if cubo is not None and cubo.sizes["time"]:
        ultima = cubo.time.values.max().astype("datetime64[D]").astype(date)
        inicio = ultima - timedelta(days=solape_dias)  # por si se publicaron escenas tarde
    else:
        inicio = hoy - timedelta(days=dias_inicio)

    while inicio <= hoy:
        fin = min(inicio + timedelta(days=bloque_dias), hoy + timedelta(days=1))
        items = buscar_items(inicio, fin)
        if cubo is not None:
            conocidas = {str(t)[:10] for t in cubo.time.values}
            items = [it for it in items if it.datetime.date().isoformat() not in conocidas]
        log.info("%s a %s: %d items nuevos", inicio, fin, len(items))
        nuevo = descargar(items)
        if nuevo is not None:
            cubo = nuevo if cubo is None else xr.concat([cubo, nuevo], dim="time").sortby("time")
            _guardar(cubo)
        inicio = fin + timedelta(days=1)

    if cubo is not None:
        log.info("Cubo con %d fechas", cubo.sizes["time"])
    return cubo
