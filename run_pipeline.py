"""Punto de entrada del pipeline: ingesta + detección.

Uso:
  python run_pipeline.py                      # corrida incremental (la que va en el cron)
  python run_pipeline.py --historia 540       # primera carga con 540 días de historia
  python run_pipeline.py --simular 29.1065,-110.9600,150,2026-09-20
        # agrega una fuga simulada de 150 m² desde esa fecha y vuelve a detectar
  python run_pipeline.py --solo-deteccion     # recalcula sin descargar
"""
import argparse
import logging

import config
import detect
import ingest
import storage


def main():
    p = argparse.ArgumentParser(description=f"Detector de fugas – {config.SITIO}")
    p.add_argument("--historia", type=int, default=365, help="días de historia en la primera carga")
    p.add_argument("--solo-deteccion", action="store_true")
    p.add_argument("--simular", metavar="LAT,LON,AREA_M2,DESDE[,HASTA]",
                   help="registra una fuga simulada antes de detectar")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if a.simular:
        partes = a.simular.split(",")
        lat, lon, area, desde = float(partes[0]), float(partes[1]), float(partes[2]), partes[3]
        hasta = partes[4] if len(partes) > 4 else None
        storage.agregar_simulacion(lat, lon, area, desde, hasta, "simulación por línea de comandos")
        logging.info("Simulación registrada")

    if not a.solo_deteccion:
        ingest.actualizar_cubo(dias_inicio=a.historia)
    if not config.CUBO.exists():
        raise SystemExit("No hay datos todavía: corre sin --solo-deteccion primero.")
    escenas, alarmas = detect.detectar()
    activas = [x for x in alarmas if x["estado"] in ("sospecha", "confirmada")]
    print(f"Escenas: {len(escenas)}  |  alarmas activas: {len(activas)}")
    for x in activas:
        etiqueta = " (simulada)" if x["simulada"] else ""
        print(f"  {x['estado']:<10} {x['fecha_imagen']}  {x['lat']:.5f}, {x['lon']:.5f}  "
              f"{x['area_m2']:.0f} m²  z={x['z_max']:.1f}  {x['senal']}{etiqueta}")


if __name__ == "__main__":
    main()
