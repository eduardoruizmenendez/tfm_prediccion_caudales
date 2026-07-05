#!/usr/bin/env python3
"""PUENTE temporal: descarga ERA5 vía Open-Meteo Archive API → S3 + local.

Open-Meteo Archive sirve ERA5 (resolución 0.25°/~28km) gratis, sin cola y de
una sola llamada. Se usa como puente mientras Copernicus ERA5-Land (9km, fuente
oficial del TFM) sigue descargando mes a mes en segundo plano.

Genera ficheros mensuales lluvia_historica_{year}_{mm}.csv (columnas tp, t2m,
fecha_hora) en data/input/lluvia_h/pais_vasco/ — el formato exacto que espera
generador_dataset_entrenamiento.py de Daniel.

Media areal de los 3 puntos de la cuenca Urumea (config_adquisicion_datos.py).
"""
import io
import requests
import pandas as pd

# Puntos de la cuenca Urumea (config_adquisicion_datos.py::puntos_openmeteo)
PUNTOS = {
    "Cabecera":      (43.15, -1.91),
    "Tramo_Medio":   (43.26, -1.97),
    "Desembocadura": (43.32, -1.98),
}
START = "2020-01-01"
END = "2026-06-20"
OUT_DIR = "data/input/lluvia_h/pais_vasco"

import os
os.makedirs(OUT_DIR, exist_ok=True)


def bajar_punto(lat, lon):
    url = (
        "https://archive-api.open-meteo.com/v1/archive"
        f"?latitude={lat}&longitude={lon}"
        f"&start_date={START}&end_date={END}"
        "&hourly=precipitation,temperature_2m"
        "&timezone=UTC"
    )
    r = requests.get(url, timeout=120)
    r.raise_for_status()
    h = r.json()["hourly"]
    df = pd.DataFrame({
        "fecha_hora": pd.to_datetime(h["time"]),
        "precipitation": h["precipitation"],
        "temperature_2m": h["temperature_2m"],
    })
    return df


if __name__ == "__main__":
    print(f"🌐 Open-Meteo Archive (ERA5 28km) · {START} → {END}")
    dfs = []
    for nombre, (lat, lon) in PUNTOS.items():
        print(f"   ↓ {nombre} ({lat},{lon})...")
        dfs.append(bajar_punto(lat, lon).set_index("fecha_hora"))

    # Media areal de la cuenca (los 3 puntos)
    concat = pd.concat(dfs)
    media = concat.groupby(level=0).mean().reset_index()
    media.rename(columns={"precipitation": "tp", "temperature_2m": "t2m"}, inplace=True)
    media = media.dropna(subset=["tp"]).sort_values("fecha_hora").reset_index(drop=True)

    print(f"   📊 {len(media)} horas, rango tp {media['tp'].min():.2f}-{media['tp'].max():.2f}mm")

    # Borrar los lluvia_historica_*.csv previos (Copernicus, unidades distintas)
    # para no mezclar metros/mm ni K/°C en el dataset puente.
    for f in os.listdir(OUT_DIR):
        if f.startswith("lluvia_historica_") and f.endswith(".csv"):
            os.remove(os.path.join(OUT_DIR, f))

    # Trocear por mes con el formato que espera el generador de Daniel
    media["_ym"] = media["fecha_hora"].dt.strftime("%Y_%m")
    n = 0
    for ym, g in media.groupby("_ym"):
        g.drop(columns="_ym").to_csv(f"{OUT_DIR}/lluvia_historica_{ym}.csv", index=False)
        n += 1
    print(f"🏁 {n} ficheros mensuales escritos en {OUT_DIR}/")
