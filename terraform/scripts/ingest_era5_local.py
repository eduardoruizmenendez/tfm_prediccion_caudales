#!/usr/bin/env python3
"""Ingesta local ERA5-Land (Copernicus CDS) → S3 bronze/era5/urumea/.

Adaptación de copernicus_masivo_lluvia_h.py para subir directo a S3,
secuencial (sin saturar la cola de CDS). Skip si ya existe en S3.

Uso:  python3 ingest_era5_local.py [year_inicio [month_inicio]]
"""
import os
import sys
import boto3
import cdsapi
import xarray as xr
from datetime import datetime

BUCKET = "tfm-caudales-398681517622"
CUENCA = "urumea"
REGION = "eu-south-2"
NC_TMP = "/tmp/era5_temp.nc"
COORDENADAS = [43.10, -2.05, 43.35, -1.75]  # [Norte, Oeste, Sur, Este]

S3 = boto3.client("s3", region_name=REGION)


def procesar_netcdf_a_dataframe(ruta_netcdf, coordenadas):
    norte, oeste, sur, este = coordenadas
    try:
        with xr.open_dataset(ruta_netcdf) as ds:
            if ds.latitude.values[0] > ds.latitude.values[-1]:
                ds_recortado = ds.sel(latitude=slice(sur, norte), longitude=slice(oeste, este))
            else:
                ds_recortado = ds.sel(latitude=slice(norte, sur), longitude=slice(oeste, este))
            ds_medio = ds_recortado.mean(dim=["latitude", "longitude"])
            df = ds_medio.to_dataframe().reset_index()
            col_t = next((c for c in ["time", "valid_time", "timestamp"] if c in df.columns), None)
            if col_t:
                df.rename(columns={col_t: "fecha_hora"}, inplace=True)
            cols = ["fecha_hora"] + [c for c in df.columns
                    if c not in ("fecha_hora", "latitude", "longitude", "spatial_ref", "crs")]
            return df[cols].sort_values("fecha_hora").reset_index(drop=True)
    except Exception as e:
        print(f"❌ Error NetCDF: {e}")
        return None


def configurar_credenciales_cds():
    ruta_rc = os.path.expanduser("~/.cdsapirc")
    with open(ruta_rc, "w") as f:
        f.write("url: https://cds.climate.copernicus.eu/api\n")
        f.write("key: b1c8ed63-d58a-4ca0-b6a8-0068ce339221")


def s3_existe(year, month):
    key = f"bronze/era5/{CUENCA}/{year}/{month:02d}/lluvia_temp.csv"
    try:
        S3.head_object(Bucket=BUCKET, Key=key)
        return True
    except Exception:
        return False


def descargar_mes(year, month):
    s3_key = f"bronze/era5/{CUENCA}/{year}/{month:02d}/lluvia_temp.csv"
    if s3_existe(year, month):
        print(f"   ⏭️  Skip {year}-{month:02d} — ya existe en S3")
        return True

    print(f"   📡 ERA5-Land {year}-{month:02d}...")
    c = cdsapi.Client()
    if os.path.exists(NC_TMP):
        os.remove(NC_TMP)

    dias = [f"{i:02d}" for i in range(1, 32)]
    if month in [4, 6, 9, 11]:
        dias = dias[:-1]
    if month == 2:
        dias = dias[:-3] if (year % 4 == 0) else dias[:-2]

    peticion = {
        "variable": ["total_precipitation", "2m_temperature"],
        "year": str(year), "month": f"{month:02d}", "day": dias,
        "time": [f"{i:02d}:00" for i in range(24)],
        "area": COORDENADAS, "data_format": "netcdf", "download_format": "unarchived",
    }
    try:
        c.retrieve("reanalysis-era5-land", peticion, NC_TMP)
        df = procesar_netcdf_a_dataframe(NC_TMP, COORDENADAS)
        if df is None:
            raise RuntimeError("procesar_netcdf devolvió None")
        cols = ["fecha_hora"] + [c for c in df.columns if c in ("tp", "t2m")]
        df = df[cols]
        if "tp" in df.columns:
            df = df.dropna(subset=["tp"])
        if os.path.exists(NC_TMP):
            os.remove(NC_TMP)
        S3.put_object(Bucket=BUCKET, Key=s3_key,
                      Body=df.to_csv(index=False).encode("utf-8"), ContentType="text/csv")
        print(f"   ✅ {len(df)} filas → s3://{BUCKET}/{s3_key}")
        return True
    except Exception as e:
        print(f"   ❌ Error {year}-{month:02d}: {e}")
        if os.path.exists(NC_TMP):
            os.remove(NC_TMP)
        return False


if __name__ == "__main__":
    configurar_credenciales_cds()
    sy = int(sys.argv[1]) if len(sys.argv) > 1 else 2020
    sm = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    now = datetime.now()
    ok = total = 0
    print(f"🚀 ERA5-Land local → S3 ({sy}-{sm:02d} → {now.year}-{now.month:02d})")
    for year in range(sy, now.year + 1):
        for month in range(1, 13):
            if year == sy and month < sm:
                continue
            if year == now.year and month > now.month:
                break
            total += 1
            if descargar_mes(year, month):
                ok += 1
    print(f"\n🏁 {ok}/{total} meses en S3")
