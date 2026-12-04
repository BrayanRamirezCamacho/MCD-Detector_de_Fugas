"""Dashboard del detector de fugas.

    streamlit run app.py
"""
import json
from datetime import date, datetime

import altair as alt
import folium
import matplotlib
import numpy as np
import pandas as pd
import streamlit as st
import xarray as xr
from pyproj import Transformer
from shapely.geometry import mapping
from streamlit_folium import st_folium

import config
import detect
import storage

st.set_page_config(page_title=f"Fugas – {config.SITIO}", page_icon="💧", layout="wide")

AGUA = "#1C6BA0"
AGUA_CLARO = "#7FB3D5"
PALO_VERDE = "#5E7D2E"
TINTA = "#22302A"
GRIS = "#8A9389"
A_GEO = Transformer.from_crs(config.CRS, "EPSG:4326", always_xy=True).transform

st.markdown("""
<link href="https://fonts.googleapis.com/css2?family=Atkinson+Hyperlegible:wght@400;700&display=swap" rel="stylesheet">
<style>
html, body, [class*="css"], .stMarkdown, .stButton button, input, label {
  font-family: 'Atkinson Hyperlegible', system-ui, sans-serif !important;
}
h1 { font-size: 2.1rem !important; font-weight: 700 !important; letter-spacing: -0.01em; margin-bottom: 0 !important; }
.estado { font-size: 1.05rem; color: #4A5650; margin-top: .2rem; }
.estado b { color: #22302A; }
.alarma { border-left: 4px solid var(--c); padding: .55rem .8rem; margin-bottom: .6rem;
          background: #FFFFFF; border-radius: 0 6px 6px 0; }
.alarma .t { font-weight: 700; font-size: 1.02rem; }
.alarma .d { color: #4A5650; font-size: .92rem; line-height: 1.45; }
.vacio { color: #4A5650; padding: 1rem 0; }
</style>
""", unsafe_allow_html=True)


# --- Datos ---------------------------------------------------------------------
@st.cache_data(ttl=600)
def cargar_tablas():
    with storage.conectar() as con:
        escenas = pd.read_sql("SELECT * FROM escenas ORDER BY fecha", con)
        alarmas = pd.read_sql("SELECT * FROM alarmas ORDER BY fecha_imagen DESC", con)
        sims = pd.read_sql("SELECT * FROM simulaciones", con)
    return escenas, alarmas, sims


@st.cache_data(ttl=600)
def cargar_anomalias():
    if not config.ANOMALIAS.exists():
        return None
    return xr.open_dataset(config.ANOMALIAS).load()


def limites_latlon(ds):
    res = abs(float(ds.x[1] - ds.x[0]))
    x0, x1 = float(ds.x.min()) - res / 2, float(ds.x.max()) + res / 2
    y0, y1 = float(ds.y.min()) - res / 2, float(ds.y.max()) + res / 2
    (lon0, lat0), (lon1, lat1) = A_GEO(x0, y0), A_GEO(x1, y1)
    return [[lat0, lon0], [lat1, lon1]]


def capa_anomalia(ds, fecha):
    """Imagen RGBA: transparente donde no hay cambio, azul agua creciente con el z."""
    t = np.datetime64(fecha)
    z = np.fmax(ds.z_humedad.sel(time=t).values, ds.z_oscurecimiento.sel(time=t).values)
    nivel = np.clip((np.nan_to_num(z, nan=0) - 2) / 4, 0, 1)
    rgba = np.zeros(z.shape + (4,))
    rgba[..., :3] = matplotlib.colors.to_rgb(AGUA)
    rgba[..., 3] = nivel * 0.85
    cand = ds.candidato.sel(time=t).values.astype(bool)
    rgba[cand, 3] = np.maximum(rgba[cand, 3], 0.9)
    if ds.y.values[0] < ds.y.values[-1]:
        rgba = rgba[::-1]
    return rgba


def fecha_larga(iso):
    meses = "ene feb mar abr may jun jul ago sep oct nov dic".split()
    d = date.fromisoformat(iso[:10])
    return f"{d.day} {meses[d.month - 1]} {d.year}"


def recargar():
    st.cache_data.clear()
    st.rerun()


escenas, alarmas, sims = cargar_tablas()
anom = cargar_anomalias()

if escenas.empty or anom is None:
    st.title(config.SITIO)
    st.markdown("Todavía no hay imágenes procesadas. Corre `python run_pipeline.py` "
                "para descargar la historia del sitio y calcular la línea base.")
    st.stop()

ok = escenas[escenas.estado == "ok"]
activas = alarmas[alarmas.estado.isin(["sospecha", "confirmada"])]
ultima = escenas.iloc[-1]
ultima_ok = ok.iloc[-1] if not ok.empty else None

# --- Encabezado ------------------------------------------------------------------
st.title(config.SITIO)
n_conf = int((activas.estado == "confirmada").sum())
n_sosp = int((activas.estado == "sospecha").sum())
if activas.empty:
    resumen = "Sin fugas activas"
else:
    partes = []
    if n_conf:
        partes.append(f"<b>{n_conf} confirmada{'s' if n_conf > 1 else ''}</b>")
    if n_sosp:
        partes.append(f"<b>{n_sosp} en sospecha</b>")
    resumen = "Fugas activas: " + " y ".join(partes)
dias = (date.today() - date.fromisoformat(ultima_ok.fecha)).days if ultima_ok is not None else None
despues = escenas[escenas.fecha > ultima_ok.fecha].estado.value_counts() if ultima_ok is not None else {}
motivo = ""
if dias and dias > 7 and len(despues):
    partes = []
    for k, txt in [("lluvia", "con lluvia reciente"), ("nublada", "con nubes"), ("bruma", "con bruma")]:
        if despues.get(k, 0):
            partes.append(f"{despues[k]} {txt}")
    motivo = (f" Desde entonces el satélite ha pasado {int(despues.sum())} veces, "
              f"pero no se pudieron evaluar: {', '.join(partes)}.")
st.markdown(
    f"<p class='estado'>{resumen}. Última imagen evaluada: {fecha_larga(ultima_ok.fecha)}"
    f" (hace {dias} día{'s' if dias != 1 else ''}).{motivo}</p>",
    unsafe_allow_html=True)

# --- Mapa y lista de alarmas -----------------------------------------------------
col_mapa, col_lista = st.columns([1.75, 1.25], gap="large")

with col_lista:
    st.subheader("Alarmas")
    ver = st.radio("Mostrar", ["Activas", "Todas"], horizontal=True, label_visibility="collapsed")
    lista = activas if ver == "Activas" else alarmas
    if lista.empty:
        st.markdown("<p class='vacio'>No hay alarmas activas. El sistema revisa el sitio cada vez que "
                    "pasa un satélite despejado, aproximadamente cada 2 a 5 días. Para ver cómo se "
                    "ve una alarma, simula una fuga desde el panel lateral.</p>", unsafe_allow_html=True)
    seleccion = st.session_state.get("alarma_sel")
    for _, a in lista.iterrows():
        color = {"confirmada": AGUA, "sospecha": AGUA_CLARO}.get(a.estado, GRIS)
        etiqueta = {"confirmada": "Fuga confirmada", "sospecha": "Posible fuga",
                    "atendida": "Atendida", "falso_positivo": "Descartada"}[a.estado]
        sim = " (simulación)" if a.simulada else ""
        visto = (f"vista en {a.n_escenas} imágenes, última del {fecha_larga(a.ultima_imagen)}"
                 if a.n_escenas > 1 else "vista en 1 imagen")
        st.markdown(
            f"<div class='alarma' style='--c:{color}'><div class='t'>{etiqueta}{sim}</div>"
            f"<div class='d'>Aparece en la imagen del {fecha_larga(a.fecha_imagen)}, {visto}.<br>"
            f"{a.lat:.5f}, {a.lon:.5f}. Unos {a.area_m2:.0f} m² afectados, señal de {a.senal}.</div></div>",
            unsafe_allow_html=True)
        c1, c2, c3 = st.columns([0.8, 1.1, 1.1])
        if c1.button("Ver", key=f"ver{a.id}", width="stretch"):
            st.session_state["alarma_sel"] = a.id
            st.session_state["fecha_sel"] = a.ultima_imagen
            st.rerun()
        if a.estado in ("sospecha", "confirmada"):
            if c2.button("Atendida", key=f"at{a.id}", width="stretch"):
                storage.cambiar_estado(a.id, "atendida")
                recargar()
            if c3.button("Descartar", key=f"fp{a.id}", width="stretch"):
                storage.cambiar_estado(a.id, "falso_positivo")
                recargar()
        st.markdown(f"[Abrir en Google Maps](https://www.google.com/maps?q={a.lat},{a.lon})")

with col_mapa:
    fechas_ok = ok.fecha.tolist()
    por_defecto = st.session_state.get("fecha_sel", fechas_ok[-1])
    if por_defecto not in fechas_ok:
        por_defecto = fechas_ok[-1]
    fecha = st.select_slider("Imagen", options=fechas_ok, value=por_defecto, format_func=fecha_larga)

    centro = [config.AOI.centroid.y, config.AOI.centroid.x]
    sel = alarmas[alarmas.id == seleccion]
    if not sel.empty:
        centro = [sel.iloc[0].lat, sel.iloc[0].lon]
    m = folium.Map(location=centro, zoom_start=17, tiles=None, control_scale=True)
    folium.TileLayer(
        "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Esri, Maxar, Earthstar Geographics", name="Satélite", max_zoom=19).add_to(m)
    folium.GeoJson(mapping(config.AOI), name="Sitio",
                   style_function=lambda _: dict(color="#F3F4F0", weight=2, fill=False, dashArray="6 4")).add_to(m)
    folium.raster_layers.ImageOverlay(capa_anomalia(anom, fecha), bounds=limites_latlon(anom),
                                      mercator_project=True, name="Cambio de humedad").add_to(m)
    for _, a in alarmas.iterrows():
        if a.fecha_imagen > fecha:
            continue
        activa = a.estado in ("sospecha", "confirmada") and a.ultima_imagen >= fecha
        color = AGUA if a.estado == "confirmada" else (AGUA_CLARO if a.estado == "sospecha" else GRIS)
        folium.GeoJson(json.loads(a.geojson),
                       style_function=lambda _, c=color: dict(color=c, weight=2, fillOpacity=0)).add_to(m)
        folium.CircleMarker([a.lat, a.lon], radius=9 if activa else 6, color="#FFFFFF", weight=2,
                            fill=True, fill_color=color, fill_opacity=1,
                            tooltip=f"{fecha_larga(a.fecha_imagen)}: {a.area_m2:.0f} m²").add_to(m)
    for _, s in sims.iterrows():
        folium.Circle([s.lat, s.lon], radius=float(np.sqrt(s.area_m2 / np.pi)), color="#FFFFFF",
                      weight=1, dash_array="3 3", fill=False, tooltip="Fuga simulada").add_to(m)
    mapa = st_folium(m, height=560, width="stretch", returned_objects=["last_clicked"])
    st.caption("Azul: aumento de humedad respecto a la línea base de cada punto. "
               "Haz clic en el mapa para tomar coordenadas para una simulación.")

# --- Serie de tiempo -------------------------------------------------------------
st.subheader("Humedad en el tiempo")
if not sel.empty:
    a = sel.iloc[0]
    x, y = Transformer.from_crs("EPSG:4326", config.CRS, always_xy=True).transform(a.lon, a.lat)
    serie = anom.ndmi.sel(x=x, y=y, method="nearest").to_series().dropna()
    titulo = f"NDMI en la alarma {fecha_larga(a.fecha_imagen)} comparado con el promedio del sitio"
else:
    serie = None
    titulo = "NDMI promedio del sitio. Selecciona una alarma para comparar un punto."
st.caption(titulo)

sitio = escenas[escenas.estado.isin(["ok", "sin_base"])][["fecha", "ndmi_medio"]].rename(
    columns={"ndmi_medio": "ndmi"}).assign(serie="Promedio del sitio")
datos = [sitio]
if serie is not None:
    datos.append(pd.DataFrame({"fecha": serie.index.strftime("%Y-%m-%d"), "ndmi": serie.values,
                               "serie": "Punto de la alarma"}))
df = pd.concat(datos)
df["fecha"] = pd.to_datetime(df["fecha"])
lineas = alt.Chart(df).mark_line(point=alt.OverlayMarkDef(size=18)).encode(
    x=alt.X("fecha:T", title=None),
    y=alt.Y("ndmi:Q", title="NDMI", scale=alt.Scale(zero=False)),
    color=alt.Color("serie:N", title=None, scale=alt.Scale(
        domain=["Promedio del sitio", "Punto de la alarma"], range=[PALO_VERDE, AGUA]),
        legend=alt.Legend(orient="top")),
)
lluvia = escenas[escenas.estado == "lluvia"].assign(fecha=lambda d: pd.to_datetime(d.fecha))
reglas = alt.Chart(lluvia).mark_rule(color=GRIS, strokeDash=[2, 3]).encode(
    x="fecha:T", tooltip=[alt.Tooltip("fecha:T", title="Lluvia"), alt.Tooltip("lluvia_mm:Q", title="mm")])
st.altair_chart((reglas + lineas).properties(height=240), width="stretch")
st.caption("Las líneas punteadas marcan imágenes descartadas por lluvia reciente.")

# --- Barra lateral: operación y simulación -----------------------------------------
with st.sidebar:
    st.header("Operación")
    conteo = escenas.estado.value_counts()
    nombres = {"ok": "evaluadas", "nublada": "con nubes", "lluvia": "con lluvia reciente",
               "bruma": "con bruma o polvo", "sin_base": "usadas para la línea base"}
    st.markdown("\n".join(f"- {conteo.get(k, 0)} {v}" for k, v in nombres.items()))
    st.markdown(f"Última pasada del satélite: {fecha_larga(ultima.fecha)} ({ultima.plataforma}).")
    if st.button("Actualizar datos", width="stretch"):
        recargar()

    sens_csv = config.DATA / "sensibilidad.csv"
    if sens_csv.exists():
        st.header("Qué puede detectar")
        sens = pd.read_csv(sens_csv).groupby("area").detectada.mean().mul(100).round()
        st.markdown("Porcentaje de fugas simuladas que el sistema detectó, según el área de suelo mojado:")
        st.markdown("\n".join(f"- {a} m²: {p:.0f} %" for a, p in sens.items()))
        st.caption("La franja de 10 m junto a las calles no se vigila: ahí los píxeles mezclan banqueta y sitio.")

    st.header("Simular una fuga")
    st.markdown("Agrega una mancha de suelo mojado sobre las imágenes reales para ver si el "
                "sistema la detecta. Sirve para demostrar el sistema y planear pruebas en campo.")
    clic = (mapa or {}).get("last_clicked") or {}
    lat = st.number_input("Latitud", value=float(clic.get("lat", config.AOI.centroid.y)), format="%.6f")
    lon = st.number_input("Longitud", value=float(clic.get("lng", config.AOI.centroid.x)), format="%.6f")
    area = st.slider("Área mojada (m²)", 10, 600, 150, step=10)
    desde = st.select_slider("Empieza en la imagen", options=fechas_ok,
                             value=fechas_ok[max(0, len(fechas_ok) - 4)], format_func=fecha_larga)
    if st.button("Simular fuga", type="primary", width="stretch"):
        storage.agregar_simulacion(lat, lon, area, desde, None, "simulación desde el dashboard")
        with st.spinner("Recalculando la detección"):
            detect.detectar()
        recargar()
    if not sims.empty and st.button("Borrar simulaciones", width="stretch"):
        with storage.conectar() as con:
            con.execute("DELETE FROM simulaciones")
        with st.spinner("Recalculando la detección"):
            detect.detectar()
        recargar()
