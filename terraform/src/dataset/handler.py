"""Generación de la matriz de entrenamiento.

Adaptación literal de `generador_dataset_entrenamiento.py` de Daniel.

Fuentes que lee de S3 (zona bronze):
  - bronze/era5/{cuenca}/**/lluvia_temp.csv         → tp, t2m (Copernicus ERA5-Land)
  - bronze/hidro_hist/{cuenca}/historico_completo.csv → nivel_m, caudal_m3s (Euskalmet)

Salida (zona gold):
  gold/{cuenca}/matriz_entrenamiento_REAL_ESTACION.csv

Columnas producidas (literal del generador de Daniel):
  tp, t2m, nivel_m, caudal_m3s,
  p_acum_12h, p_acum_24h,
  fc_tp_1h, fc_tp_4h, fc_tp_8h, fc_tp_12h, fc_tp_24h,
  hidro_t-1, hidro_t-4, hidro_t-8, hidro_t-12, hidro_t-24,
  mes, sen_mes, cos_mes,
  TARGET_t+1, TARGET_t+4, TARGET_t+8, TARGET_t+12, TARGET_t+24
"""
import io
import os

import boto3
import numpy as np
import pandas as pd

S3 = boto3.client("s3")
BUCKET = os.environ["BUCKET_NAME"]
CUENCA = os.environ.get("CUENCA", "urumea")

VARIANTES_TIEMPO = ["fecha_hora", "valid_time", "time", "fecha", "timestamp"]


def _list_csvs(prefix: str):
    paginator = S3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=BUCKET, Prefix=prefix):
        for obj in page.get("Contents", []):
            if obj["Key"].endswith(".csv"):
                yield obj["Key"]


def _read_csv(key: str) -> pd.DataFrame:
    obj = S3.get_object(Bucket=BUCKET, Key=key)
    return pd.read_csv(io.BytesIO(obj["Body"].read()))


def _concat_prefix(prefix: str) -> pd.DataFrame:
    chunks = []
    for key in _list_csvs(prefix):
        try:
            chunks.append(_read_csv(key))
        except Exception as e:
            print(f"   ⚠️ Saltando {key}: {e}")
    return pd.concat(chunks, ignore_index=True) if chunks else pd.DataFrame()


def lambda_handler(event, context):
    print(f"🚀 Construyendo matriz de entrenamiento para cuenca='{CUENCA}'")

    # ------------------------------------------------------------------
    # 1. Carga de fuentes desde S3 (zona bronce)
    #    Climatología histórica: ERA5-Land de Copernicus (bronze/era5).
    #    Hidrología real: histórico de caudal/nivel (bronze/hidro_hist).
    # ------------------------------------------------------------------
    print("📖 Cargando fuentes desde S3...")
    df_era5 = _concat_prefix(f"bronze/era5/{CUENCA}/")
    df_hidro_key = f"bronze/hidro_hist/{CUENCA}/historico_completo.csv"
    try:
        df_hidro = _read_csv(df_hidro_key)
        print(f"   -> 🌊 Histórico hidrológico real cargado ({len(df_hidro)} filas)")
        es_datos_diarios_glofas = False
    except Exception:
        print("   -> ❌ No hay histórico hidrológico real. Abortando.")
        return {"status": "no-hidro-data"}

    if df_era5.empty:
        print("   -> ❌ Sin datos climáticos ERA5 en bronce. Abortando.")
        return {"status": "no-climate-data"}

    # ------------------------------------------------------------------
    # 2. Construir df_lluvia_raw con tp y t2m desde ERA5-Land
    #    ERA5 entrega tp en metros y t2m en Kelvin; la conversión a mm y °C
    #    se aplica en el motor de features (más abajo).
    # ------------------------------------------------------------------
    col_t = next((c for c in VARIANTES_TIEMPO if c in df_era5.columns), None)
    if col_t is None:
        return {"status": "no-time-column-era5"}
    df_era5 = df_era5.rename(columns={col_t: "fecha_hora_std"})
    df_era5["fecha_hora_std"] = pd.to_datetime(df_era5["fecha_hora_std"])
    if df_era5["fecha_hora_std"].dt.tz is not None:
        df_era5["fecha_hora_std"] = df_era5["fecha_hora_std"].dt.tz_localize(None)
    cols_clima = ["fecha_hora_std"] + [c for c in ["tp", "t2m"] if c in df_era5.columns]
    df_lluvia_raw = df_era5[cols_clima].copy()

    # ------------------------------------------------------------------
    # 3. Normalización temporal (literal Daniel líneas 57-76)
    # ------------------------------------------------------------------
    print("🧹 Normalizando cabeceras temporales...")
    col_t_lluvia = next((c for c in VARIANTES_TIEMPO if c in df_lluvia_raw.columns), "fecha_hora_std")
    if col_t_lluvia not in df_lluvia_raw.columns:
        print("❌ Sin columna de tiempo en datos climáticos.")
        return {"status": "error-time-climate"}

    fechas = pd.to_datetime(df_lluvia_raw[col_t_lluvia])
    df_lluvia_raw["fecha_hora_std"] = (
        fechas.dt.tz_localize(None) if fechas.dt.tz is not None else fechas
    )

    col_t_caudal = next((c for c in VARIANTES_TIEMPO if c in df_hidro.columns), None)
    if col_t_caudal is None:
        print("❌ Sin columna de tiempo en datos hidrológicos.")
        return {"status": "error-time-hidro"}
    df_hidro["fecha_hora_std"] = pd.to_datetime(df_hidro[col_t_caudal])

    # ------------------------------------------------------------------
    # 4. Agregación y selección de columnas (literal Daniel líneas 83-105)
    # ------------------------------------------------------------------
    print("⚖️ Agrupando y seleccionando variables...")
    col_tp = "tp" if "tp" in df_lluvia_raw.columns else "precipitation"
    col_t2m = "t2m" if "t2m" in df_lluvia_raw.columns else "2m_temperature"

    cols_lluvia = ["fecha_hora_std"]
    if col_tp in df_lluvia_raw.columns:
        cols_lluvia.append(col_tp)
    if col_t2m in df_lluvia_raw.columns:
        cols_lluvia.append(col_t2m)

    df_lluvia = (
        df_lluvia_raw[cols_lluvia]
        .groupby("fecha_hora_std")
        .mean()
        .reset_index()
    )

    columnas_hidro_interes = [c for c in ["nivel_m", "caudal_m3s"] if c in df_hidro.columns]
    df_caudal = (
        df_hidro.groupby("fecha_hora_std")[columnas_hidro_interes]
        .first()
        .reset_index()
    )

    # ------------------------------------------------------------------
    # 5. Merge temporal (literal Daniel líneas 107-122)
    # ------------------------------------------------------------------
    print("🔀 Cruce temporal (Left Join)...")
    df_lluvia["fecha_hora_std"] = pd.to_datetime(df_lluvia["fecha_hora_std"]).dt.tz_localize(None)
    df_caudal["fecha_hora_std"] = pd.to_datetime(df_caudal["fecha_hora_std"]).dt.tz_localize(None)
    df_lluvia = df_lluvia.sort_values("fecha_hora_std").reset_index(drop=True)
    df_caudal = df_caudal.sort_values("fecha_hora_std").reset_index(drop=True)

    df = pd.merge(df_lluvia, df_caudal, on="fecha_hora_std", how="left")
    df = df.sort_values("fecha_hora_std").reset_index(drop=True)
    df.rename(columns={"fecha_hora_std": "fecha_hora", col_tp: "tp"}, inplace=True)
    if col_t2m in df.columns:
        df.rename(columns={col_t2m: "t2m"}, inplace=True)
    if "dis24" in df.columns:
        df.rename(columns={"dis24": "caudal_m3s"}, inplace=True)

    # ------------------------------------------------------------------
    # 6. Variable target base (literal Daniel línea 126)
    # ------------------------------------------------------------------
    # Variable objetivo = CAUDAL (caudal_m3s). El Urumea dispone de caudal real
    # aforado; se prioriza sobre el nivel para el modelo de predicción de caudal.
    col_target_base = (
        "caudal_m3s"
        if "caudal_m3s" in df.columns and df["caudal_m3s"].notna().sum() > 0
        else "nivel_m"
    )
    print(f"   🎯 Variable base: '{col_target_base}'")

    df[col_target_base] = df[col_target_base].interpolate(method="linear", limit=3)
    df = df.dropna(subset=[col_target_base]).reset_index(drop=True)

    # ------------------------------------------------------------------
    # 7. Feature engineering (literal Daniel líneas 138-171)
    # ------------------------------------------------------------------
    print("🛠️ Feature engineering...")
    if "tp" in df.columns:
        if df["tp"].max() < 0.1:
            df["tp"] = df["tp"] * 1000.0  # m → mm
    if "t2m" in df.columns:
        if df["t2m"].max() > 150:
            df["t2m"] = df["t2m"] - 273.15  # K → °C

    if "tp" in df.columns:
        df["p_acum_12h"] = df["tp"].rolling(window=12, min_periods=1).sum()
        df["p_acum_24h"] = df["tp"].rolling(window=24, min_periods=1).sum()

        df["fc_tp_1h"] = df["tp"].shift(-1)
        df["fc_tp_4h"] = df["tp"].iloc[::-1].rolling(window=4, min_periods=1).sum().iloc[::-1].shift(-4)
        df["fc_tp_8h"] = df["tp"].iloc[::-1].rolling(window=8, min_periods=1).sum().iloc[::-1].shift(-8)
        df["fc_tp_12h"] = df["tp"].iloc[::-1].rolling(window=12, min_periods=1).sum().iloc[::-1].shift(-12)
        df["fc_tp_24h"] = df["tp"].iloc[::-1].rolling(window=24, min_periods=1).sum().iloc[::-1].shift(-24)

    df["hidro_t-1"] = df[col_target_base].shift(1)
    df["hidro_t-4"] = df[col_target_base].shift(4)
    df["hidro_t-8"] = df[col_target_base].shift(8)
    df["hidro_t-12"] = df[col_target_base].shift(12)
    df["hidro_t-24"] = df[col_target_base].shift(24)

    df["mes"] = df["fecha_hora"].dt.month
    df["sen_mes"] = np.sin(2 * np.pi * df["mes"] / 12)
    df["cos_mes"] = np.cos(2 * np.pi * df["mes"] / 12)

    df["TARGET_t+1"] = df[col_target_base].shift(-1)
    df["TARGET_t+4"] = df[col_target_base].shift(-4)
    df["TARGET_t+8"] = df[col_target_base].shift(-8)
    df["TARGET_t+12"] = df[col_target_base].shift(-12)
    df["TARGET_t+24"] = df[col_target_base].shift(-24)

    df_final = df.dropna(
        subset=["TARGET_t+1", "TARGET_t+4", "TARGET_t+8", "TARGET_t+12", "TARGET_t+24"]
    ).reset_index(drop=True)

    if df_final.empty:
        return {"status": "insufficient-history", "rows": 0}

    # ------------------------------------------------------------------
    # 8. Guardar en S3 (zona gold) como CSV — igual que Daniel
    # ------------------------------------------------------------------
    key = f"gold/{CUENCA}/matriz_entrenamiento_REAL_ESTACION.csv"
    csv_bytes = df_final.to_csv(index=False).encode("utf-8")
    S3.put_object(Bucket=BUCKET, Key=key, Body=csv_bytes, ContentType="text/csv")

    print(f"\n🏆 Dataset construido: {df_final.shape[0]} filas × {df_final.shape[1]} columnas.")
    print(f"💾 s3://{BUCKET}/{key}")
    return {
        "status": "ok",
        "rows": int(df_final.shape[0]),
        "cols": int(df_final.shape[1]),
        "col_target_base": col_target_base,
        "s3_key": key,
    }
