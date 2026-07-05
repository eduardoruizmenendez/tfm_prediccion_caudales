"""Lambda de inferencia en tiempo real (predicción de CAUDAL del río).

Adaptación de pipeline_prediccion.py de Eduardo al entorno serverless:
  - Modelos y escalador se cargan desde S3 (models/{cuenca}/current/).
  - El caudal actual (caudal_m3s) llega en la petición del nodo de campo (POST)
    o, en su defecto, se lee del último CSV en bronze/hidro/{cuenca}/ (S3).
  - t2m se lee del último CSV en bronze/aemet_actual/{cuenca}/.
  - La precipitación y sus acumulados se obtienen de Open-Meteo (previsión).
  - Los lags de caudal se reconstruyen del log en gold/{cuenca}/predicciones_log.csv.

Doble modo de invocación:
  - HTTP (API Gateway): el evento trae "body" (string JSON). Se responde con
    {statusCode, headers, body} para el nodo de campo (Raspberry Pi).
  - Directo (aws lambda invoke / web local): el evento es el propio diccionario
    de parámetros y se devuelve un diccionario.

Bucle de retroalimentación: cada inferencia persiste en S3 la entrada del sensor
y las predicciones emitidas (silver/inferencias/...), base del reentrenamiento.

Variables de entorno:
  BUCKET_NAME  — bucket del Data Lake
  CUENCA       — identificador de la cuenca (por defecto: urumea)
"""
import io
import os
import time
import json
import boto3
import joblib
import numpy as np
import pandas as pd
import requests
import tensorflow as tf
from datetime import datetime

os.environ["TF_CPP_MIN_LOG_LEVEL"] = "2"

S3 = boto3.client("s3")
BUCKET = os.environ["BUCKET_NAME"]
CUENCA = os.environ.get("CUENCA", "urumea")

# Coordenada central Urumea para Open-Meteo (config_adquisicion_datos.py línea 39)
OPENMETEO_LAT = 43.15
OPENMETEO_LON = -1.90
AEMET_T2M_FALLBACK = 14.5  # config_adquisicion_datos.py línea 40
CAUDAL_FALLBACK = 12.0     # caudal basal de contingencia (m3/s) si no hay dato

HORIZONTES_ABREVIADOS = ["t+1", "t+4", "t+8", "t+12", "t+24"]
MODELS_PREFIX = f"models/{CUENCA}/current"
LOG_KEY = f"gold/{CUENCA}/predicciones_log.csv"

# Cache entre invocaciones (Lambda reutiliza el contenedor)
_scaler = None
_dict_modelos_xgb = None
_dict_modelos_bilstm = None


# === COPIA LITERAL utils_adquisicion_datos.py::hacer_peticion_robusta ===
def hacer_peticion_robusta(url, headers=None, params=None, max_reintentos=3, timeout=15):
    for intento in range(1, max_reintentos + 1):
        try:
            respuesta = requests.get(url, headers=headers, params=params, timeout=timeout)
            respuesta.raise_for_status()
            return respuesta
        except requests.exceptions.RequestException as e:
            print(f"   ⚠️ [Intento {intento}/{max_reintentos}] Incidencia en la red externa: {e}")
            if intento < max_reintentos:
                print("   ⏳ Esperando 5 segundos para el próximo reintento...")
                time.sleep(5)
            else:
                print("   ❌ Se agotaron los reintentos permitidos. Servidor inaccesible.")
                return None
# ========================================================================


def _parse_event(event):
    """Devuelve (params, es_http). Soporta API Gateway (body JSON) e invocación directa."""
    if isinstance(event, dict) and "body" in event:
        raw = event.get("body") or "{}"
        try:
            return (json.loads(raw) if isinstance(raw, str) else raw) or {}, True
        except Exception:
            return {}, True
    return (event or {}), False


def _http_response(status, payload):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(payload, ensure_ascii=False),
    }


def _s3_read_latest_csv(prefix):
    """Devuelve el DataFrame del CSV más reciente bajo un prefijo S3."""
    resp = S3.list_objects_v2(Bucket=BUCKET, Prefix=prefix)
    objs = sorted(
        [o for o in resp.get("Contents", []) if o["Key"].endswith(".csv")],
        key=lambda o: o["LastModified"],
        reverse=True,
    )
    if not objs:
        return None
    body = S3.get_object(Bucket=BUCKET, Key=objs[0]["Key"])["Body"].read()
    return pd.read_csv(io.BytesIO(body))


def _cargar_artefactos():
    """Descarga scaler, modelos XGB y BiLSTM desde S3 a /tmp y los carga en memoria."""
    global _scaler, _dict_modelos_xgb, _dict_modelos_bilstm

    print("📦 [PRECARGA] Cargando estimadores y escalador en memoria RAM...")

    scaler_key = f"{MODELS_PREFIX}/scaler_{CUENCA}.pkl"
    local_scaler = "/tmp/scaler.pkl"
    S3.download_file(BUCKET, scaler_key, local_scaler)
    _scaler = joblib.load(local_scaler)

    _dict_modelos_xgb = {}
    _dict_modelos_bilstm = {}

    for h in HORIZONTES_ABREVIADOS:
        target_str = f"TARGET_{h}"

        xgb_key = f"{MODELS_PREFIX}/xgboost_{target_str}.pkl"
        local_xgb = f"/tmp/xgboost_{target_str}.pkl"
        try:
            S3.download_file(BUCKET, xgb_key, local_xgb)
            _dict_modelos_xgb[h] = joblib.load(local_xgb)
        except Exception as e:
            print(f"   ⚠️ No se pudo cargar XGB {h}: {e}")
            _dict_modelos_xgb[h] = None

        bilstm_key = f"{MODELS_PREFIX}/bilstm_{target_str}.keras"
        local_bilstm = f"/tmp/bilstm_{target_str}.keras"
        try:
            S3.download_file(BUCKET, bilstm_key, local_bilstm)
            _dict_modelos_bilstm[h] = tf.keras.models.load_model(local_bilstm)
        except Exception as e:
            print(f"   ⚠️ No se pudo cargar BiLSTM {h}: {e}")
            _dict_modelos_bilstm[h] = None

    print("   -> 🧠 Modelos residentes en RAM con éxito.")


def lambda_handler(event, context):
    global _scaler, _dict_modelos_xgb, _dict_modelos_bilstm

    params, es_http = _parse_event(event)
    fecha_actual = datetime.utcnow()
    fecha_str = fecha_actual.strftime("%Y-%m-%d %H:%M:%S")

    # Parámetros admitidos en la petición. El nodo de campo envía caudal_actual;
    # se acepta nivel_actual por compatibilidad con la web local previa.
    override = {}
    for k in ("caudal_actual", "nivel_actual", "tp", "t2m", "p_acum_12h", "p_acum_24h"):
        if params.get(k) is not None:
            try:
                override[k] = float(params[k])
            except (TypeError, ValueError):
                pass
    if "nivel_actual" in override and "caudal_actual" not in override:
        override["caudal_actual"] = override["nivel_actual"]

    # Ping de calentamiento: carga los modelos en el contenedor y retorna sin
    # inferir ni persistir. Un EventBridge periódico lo usa para evitar que el
    # arranque en frío (carga de TensorFlow + modelos) supere el timeout de API Gateway.
    if params.get("warmup"):
        if _scaler is None:
            _cargar_artefactos()
        resp = {"warm": True}
        return _http_response(200, resp) if es_http else resp

    try:
        if _scaler is None:
            _cargar_artefactos()

        # ---------------------------------------------------------------------
        # [INGESTA] Caudal actual: de la petición o del último CSV de hidro en S3
        # ---------------------------------------------------------------------
        print("\n📡 [INGESTA] Consultando datos actuales...")
        caudal_actual = override.get("caudal_actual", CAUDAL_FALLBACK)
        if "caudal_actual" not in override:
            df_hidro = _s3_read_latest_csv(f"bronze/hidro/{CUENCA}/")
            if df_hidro is not None and not df_hidro.empty:
                col = "caudal_m3s" if "caudal_m3s" in df_hidro.columns else "nivel_m"
                caudal_actual = float(df_hidro[col].iloc[-1])
                print(f"   -> 🌊 caudal_actual desde S3: {caudal_actual}")
            else:
                print(f"   -> ⚠️ Sin dato hidro en S3. Fallback {caudal_actual}")

        # Precipitación y acumulados: previsión de Open-Meteo (salvo override)
        tp_t0 = override.get("tp", 0.0)
        p_acum_12h = override.get("p_acum_12h", 0.0)
        p_acum_24h = override.get("p_acum_24h", 0.0)
        t2m_t0 = override.get("t2m", AEMET_T2M_FALLBACK)

        if not all(k in override for k in ("tp", "p_acum_12h", "p_acum_24h")):
            url_om = (
                f"https://api.open-meteo.com/v1/forecast"
                f"?latitude={OPENMETEO_LAT}&longitude={OPENMETEO_LON}"
                f"&hourly=precipitation&forecast_days=1"
            )
            resp_om = hacer_peticion_robusta(url_om, timeout=10)
            if resp_om is not None:
                try:
                    datos_om = resp_om.json()
                    if "tp" not in override:
                        tp_t0 = float(datos_om["hourly"]["precipitation"][0])
                    if "p_acum_12h" not in override:
                        p_acum_12h = float(np.sum(datos_om["hourly"]["precipitation"][:12]))
                    if "p_acum_24h" not in override:
                        p_acum_24h = float(np.sum(datos_om["hourly"]["precipitation"][:24]))
                    print(f"   -> 🌦️  Open-Meteo. tp={tp_t0} mm | p_acum_24h={p_acum_24h} mm")
                except Exception as e:
                    print(f"   -> ⚠️ Error Open-Meteo ({e}). Fallback 0.0 mm.")
            else:
                print("   -> ⚠️ Open-Meteo caída. Fallback 0.0 mm.")

        df_aemet = _s3_read_latest_csv(f"bronze/aemet_actual/{CUENCA}/")
        if df_aemet is not None and not df_aemet.empty and "ta" in df_aemet.columns:
            ta_val = df_aemet["ta"].iloc[-1]
            if pd.notna(ta_val):
                t2m_t0 = float(ta_val)
        print(f"   -> 🌡️  t2m actual: {t2m_t0} °C")

        # ---------------------------------------------------------------------
        # [HISTÓRICO] Lags de caudal desde el log de predicciones en S3
        # ---------------------------------------------------------------------
        lag_1h = lag_4h = lag_8h = lag_12h = lag_24h = caudal_actual
        df_log = None
        try:
            body = S3.get_object(Bucket=BUCKET, Key=LOG_KEY)["Body"].read()
            df_log = pd.read_csv(io.BytesIO(body))
            col_lag = "caudal_sensor_t0" if "caudal_sensor_t0" in df_log.columns else "nivel_sensor_t0"
            n = len(df_log)
            if n >= 1:
                lag_1h = float(df_log[col_lag].iloc[-1])
            lag_4h = float(df_log[col_lag].iloc[-4]) if n >= 4 else caudal_actual
            lag_8h = float(df_log[col_lag].iloc[-8]) if n >= 8 else caudal_actual
            lag_12h = float(df_log[col_lag].iloc[-12]) if n >= 12 else caudal_actual
            lag_24h = float(df_log[col_lag].iloc[-24]) if n >= 24 else caudal_actual
            print(f"   -> ✅ Histórico leído ({n} muestras). Lags de caudal calculados.")
        except Exception as e:
            print(f"   -> ℹ️ Sin log previo ({e}). Lags igualados al caudal actual.")

        mes_actual = fecha_actual.month
        sen_mes = float(np.sin(2 * np.pi * mes_actual / 12))
        cos_mes = float(np.cos(2 * np.pi * mes_actual / 12))

        # ---------------------------------------------------------------------
        # [PREPROCESAMIENTO] Vector de 13 características + StandardScaler
        # ---------------------------------------------------------------------
        vector_raw = np.array([[
            tp_t0, t2m_t0, caudal_actual, p_acum_12h, p_acum_24h,
            lag_1h, lag_4h, lag_8h, lag_12h, lag_24h,
            mes_actual, sen_mes, cos_mes,
        ]])
        vector_scaled = _scaler.transform(vector_raw)

        # ---------------------------------------------------------------------
        # [INFERENCIA] Ensemble multi-horizonte XGBoost + BiLSTM (50/50)
        # ---------------------------------------------------------------------
        registro = {"fecha_ejecucion": fecha_str, "caudal_sensor_t0": caudal_actual}
        predicciones = {}
        for h in HORIZONTES_ABREVIADOS:
            m_xgb = _dict_modelos_xgb[h]
            pred_xgb = float(m_xgb.predict(vector_scaled)[0]) if m_xgb is not None else caudal_actual
            m_bilstm = _dict_modelos_bilstm[h]
            if m_bilstm is not None:
                v3d = np.reshape(vector_scaled, (vector_scaled.shape[0], 1, vector_scaled.shape[1]))
                pred_bilstm = float(m_bilstm.predict(v3d, verbose=0).flatten()[0])
            else:
                pred_bilstm = caudal_actual
            # El caudal es una magnitud física no negativa: se recorta a 0
            pred_xgb = max(0.0, pred_xgb)
            pred_bilstm = max(0.0, pred_bilstm)
            tribunal = (0.50 * pred_xgb) + (0.50 * pred_bilstm)
            registro[f"pred_xgb_{h}"] = pred_xgb
            registro[f"pred_bilstm_{h}"] = pred_bilstm
            registro[f"pred_tribunal_{h}"] = tribunal
            predicciones[h] = {"xgb": pred_xgb, "bilstm": pred_bilstm, "tribunal": tribunal}

        # ---------------------------------------------------------------------
        # [PERSISTENCIA] Log de lags (CSV) + bucle de retroalimentación (JSON)
        # ---------------------------------------------------------------------
        df_fila = pd.DataFrame([registro])
        df_final = pd.concat([df_log, df_fila], ignore_index=True) if df_log is not None else df_fila
        S3.put_object(Bucket=BUCKET, Key=LOG_KEY,
                      Body=df_final.to_csv(index=False).encode("utf-8"), ContentType="text/csv")

        # Registro inmutable para el reentrenamiento: entrada del sensor + predicción
        feedback = {
            "timestamp": fecha_str,
            "cuenca": CUENCA,
            "entrada": {
                "caudal_actual": caudal_actual, "tp": tp_t0, "t2m": t2m_t0,
                "p_acum_12h": p_acum_12h, "p_acum_24h": p_acum_24h,
            },
            "predicciones_caudal": {h: predicciones[h]["tribunal"] for h in HORIZONTES_ABREVIADOS},
        }
        fb_key = (f"silver/inferencias/{CUENCA}/{fecha_actual:%Y/%m/%d}/"
                  f"{fecha_actual:%Y%m%dT%H%M%S}.json")
        S3.put_object(Bucket=BUCKET, Key=fb_key,
                      Body=json.dumps(feedback, ensure_ascii=False).encode("utf-8"),
                      ContentType="application/json")

        resultado = {
            "cuenca": CUENCA,
            "fecha_ejecucion": fecha_str,
            "caudal_sensor_t0": caudal_actual,
            "unidad": "m3/s",
            "predicciones": predicciones,
        }
        print("🏆 Inferencia de caudal completada:",
              {h: round(predicciones[h]["tribunal"], 3) for h in HORIZONTES_ABREVIADOS})
        return _http_response(200, resultado) if es_http else resultado

    except Exception as e:
        print(f"❌ Error en la inferencia: {e}")
        if es_http:
            return _http_response(500, {"error": str(e)})
        raise
