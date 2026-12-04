"""Almacenamiento en SQLite: escenas procesadas, alarmas y simulaciones.

SQLite basta para el MVP; el esquema está pensado para migrar a PostGIS
sin cambiar la lógica (la geometría se guarda como GeoJSON).
"""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

import config

ESQUEMA = """
CREATE TABLE IF NOT EXISTS escenas (
    fecha            TEXT PRIMARY KEY,   -- fecha de la imagen (UTC, YYYY-MM-DD)
    plataforma       TEXT,
    fraccion_valida  REAL,               -- fracción despejada dentro del AOI
    lluvia_mm        REAL,               -- lluvia acumulada en los días previos
    estado           TEXT,               -- ok | nublada | lluvia | sin_base
    n_candidatos     INTEGER,
    ndmi_medio       REAL,
    area_amplia_m2   REAL,               -- manchas descartadas por ser demasiado grandes (riego de sector)
    procesada_en     TEXT
);

CREATE TABLE IF NOT EXISTS alarmas (
    id                  TEXT PRIMARY KEY,
    lat                 REAL,
    lon                 REAL,
    geojson             TEXT,
    fecha_imagen        TEXT,            -- primera imagen donde aparece
    ultima_imagen       TEXT,            -- última imagen donde sigue visible
    n_escenas           INTEGER,
    area_m2             REAL,
    z_max               REAL,
    delta_ndmi          REAL,
    senal               TEXT,            -- humedad | oscurecimiento | ambas
    estado              TEXT,            -- sospecha | confirmada | atendida | falso_positivo
    simulada            INTEGER DEFAULT 0,
    registrada_en       TEXT,            -- cuándo la registró el sistema
    nota                TEXT
);

CREATE TABLE IF NOT EXISTS simulaciones (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    lat         REAL,
    lon         REAL,
    area_m2     REAL,
    desde       TEXT,                    -- fecha de inicio de la fuga simulada
    hasta       TEXT,                    -- fecha de reparación (NULL = sigue activa)
    descripcion TEXT
);
"""

ESTADOS_MANUALES = ("atendida", "falso_positivo")


def ahora():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def conectar():
    config.DATA.mkdir(exist_ok=True)
    con = sqlite3.connect(config.DB)
    con.row_factory = sqlite3.Row
    con.executescript(ESQUEMA)
    try:
        yield con
        con.commit()
    finally:
        con.close()


def guardar_escena(con, **campos):
    campos["procesada_en"] = ahora()
    cols = ", ".join(campos)
    marcas = ", ".join("?" for _ in campos)
    con.execute(f"INSERT OR REPLACE INTO escenas ({cols}) VALUES ({marcas})", tuple(campos.values()))


def guardar_alarma(con, alarma: dict):
    """Inserta o actualiza una alarma sin pisar lo que el usuario ya decidió.

    La detección se recalcula completa en cada corrida (es barata y la hace
    reproducible), así que una alarma existente conserva su fecha de registro
    original y cualquier estado que el equipo haya asignado a mano.
    """
    previa = con.execute("SELECT estado, registrada_en, nota FROM alarmas WHERE id = ?",
                         (alarma["id"],)).fetchone()
    if previa:
        alarma["registrada_en"] = previa["registrada_en"]
        alarma["nota"] = previa["nota"]
        if previa["estado"] in ESTADOS_MANUALES:
            alarma["estado"] = previa["estado"]
    else:
        alarma["registrada_en"] = ahora()
        alarma.setdefault("nota", None)
    cols = ", ".join(alarma)
    marcas = ", ".join("?" for _ in alarma)
    con.execute(f"INSERT OR REPLACE INTO alarmas ({cols}) VALUES ({marcas})", tuple(alarma.values()))


def cambiar_estado(id_alarma: str, estado: str, nota: str | None = None):
    with conectar() as con:
        con.execute("UPDATE alarmas SET estado = ?, nota = COALESCE(?, nota) WHERE id = ?",
                    (estado, nota, id_alarma))


def simulaciones_activas(con):
    return [dict(r) for r in con.execute("SELECT * FROM simulaciones")]


def agregar_simulacion(lat, lon, area_m2, desde, hasta=None, descripcion=""):
    with conectar() as con:
        con.execute(
            "INSERT INTO simulaciones (lat, lon, area_m2, desde, hasta, descripcion) VALUES (?,?,?,?,?,?)",
            (lat, lon, area_m2, desde, hasta, descripcion),
        )
