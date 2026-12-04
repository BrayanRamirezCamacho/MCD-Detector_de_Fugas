"""Mide el área mínima detectable inyectando fugas simuladas sobre imágenes reales.

Usa una base de datos temporal, así que no altera las alarmas del dashboard.
    python evaluar_sensibilidad.py
"""
import logging
import sqlite3
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
from pyproj import Transformer
from shapely.geometry import Point

import config
import detect

AREAS = [int(a) for a in sys.argv[1].split(",")] if len(sys.argv) > 1 else [50, 100, 200, 300, 400, 600]
N_LUGARES = 10
SEPARACION_M = 110
ESCENAS_DURACION = 4  # la fuga dura 4 pasadas útiles antes de "repararse"


def lugares(n, sep, semilla=7):
    """Puntos dentro del sitio, separados entre sí y del borde."""
    a_utm = Transformer.from_crs("EPSG:4326", config.CRS, always_xy=True)
    a_geo = Transformer.from_crs(config.CRS, "EPSG:4326", always_xy=True)
    from shapely.ops import transform
    poli = transform(a_utm.transform, config.AOI).buffer(-30)
    rng = np.random.default_rng(semilla)
    x0, y0, x1, y1 = poli.bounds
    pts = []
    for _ in range(5000):
        p = Point(rng.uniform(x0, x1), rng.uniform(y0, y1))
        if poli.contains(p) and all(p.distance(q) >= sep for q in pts):
            pts.append(p)
        if len(pts) == n:
            break
    return [a_geo.transform(p.x, p.y)[::-1] for p in pts]


def main():
    logging.basicConfig(level=logging.WARNING)
    base_real = sqlite3.connect(config.DB)
    ok = [r[0] for r in base_real.execute("SELECT fecha FROM escenas WHERE estado='ok' ORDER BY fecha")]
    inicios = [ok[len(ok) // 4], ok[len(ok) // 2], ok[3 * len(ok) // 4]]
    pts = lugares(N_LUGARES, SEPARACION_M)
    tmp = Path(tempfile.mkdtemp())
    config.ANOMALIAS = tmp / "anom.nc"
    filas = []
    for area in AREAS:
        for ini in inicios:
            i = ok.index(ini)
            fin = ok[min(i + ESCENAS_DURACION - 1, len(ok) - 1)]
            config.DB = tmp / f"sim_{area}_{ini}.db"
            con = sqlite3.connect(config.DB)
            con.close()
            import storage
            for lat, lon in pts:
                storage.agregar_simulacion(lat, lon, area, ini, fin, "prueba de sensibilidad")
            _, alarmas = detect.detectar()
            for lat, lon in pts:
                hits = [a for a in alarmas if a["simulada"] and ini <= a["fecha_imagen"] <= fin
                        and np.hypot(a["lat"] - lat, (a["lon"] - lon) * np.cos(np.radians(lat))) * 111_000
                        <= np.sqrt(area / np.pi) + 25]
                pasadas = (ok.index(min(h["fecha_imagen"] for h in hits)) - i + 1) if hits else None
                confirmada = any(h["estado"] == "confirmada" for h in hits)
                filas.append(dict(area=area, inicio=ini, detectada=bool(hits), confirmada=confirmada,
                                  pasadas=pasadas))
            print(f"{area} m² desde {ini}: {sum(f['detectada'] for f in filas[-N_LUGARES:])}/{N_LUGARES}",
                  flush=True)
    df = pd.DataFrame(filas)
    salida = config.BASE / "data" / "sensibilidad.csv"
    if salida.exists():  # conserva resultados de otras áreas evaluadas antes
        df = pd.concat([pd.read_csv(salida).query("area not in @AREAS"), df])
    df = df.sort_values(["area", "inicio"])
    resumen = df.groupby("area").agg(detectadas=("detectada", "mean"), confirmadas=("confirmada", "mean"),
                                     pasadas_promedio=("pasadas", "mean"))
    print("\n", (resumen * [100, 100, 1]).round(1).to_string())
    df.to_csv(salida, index=False)


if __name__ == "__main__":
    sys.exit(main())
