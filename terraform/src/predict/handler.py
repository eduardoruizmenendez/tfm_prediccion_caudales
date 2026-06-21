"""Lambda de inferencia en tiempo real.

Adaptación literal de pipeline_prediccion.py de Eduardo, con las siguientes
adaptaciones mínimas para Lambda:
  - Modelos y scaler se cargan desde S3 (models/{cuenca}/current/) en lugar
    de disco local.
  - nivel_actual se lee del último CSV en bronze/hidro/{cuenca}/ (S3).
  - t2m_t0 se lee del último CSV en bronze/aemet_actual/{cuenca}/ (S3).
  - Lags hidrológicos se leen del log de predicciones en S3.
  - El log de predicciones se persiste en S3 (gold/{cuenca}/predicciones_log.csv).
  - hacer_peticion_robusta copiada inline desde utils_adquisicion_datos.py.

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
import tempfile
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

    print("📦 [1/6 - PRECARGA] Cargando estimadores y escalador en memoria RAM...")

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

    print("   -> 🧠 Estructuras de grafos compiladas. Modelos residentes en RAM con éxito.")


def lambda_handler(event, context):
    global _scaler, _dict_modelos_xgb, _dict_modelos_bilstm

    fecha_actual = datetime.utcnow()
    fecha_str = fecha_actual.strftime("%Y-%m-%d %H:%M:%S")

    # === LITERAL pipeline_prediccion.py::PRECARGA ===
    if _scaler is None:
        _cargar_artefactos()

    # =========================================================================
    # [2/6 - INGESTA] nivel_actual desde último CSV de hidro en S3
    # Equivalente a obtener_argumentos_cuenca_y_nivel() en Eduardo
    # =========================================================================
    print("\n📡 [2/6 - INGESTA] Consultando datos actuales desde S3 y APIs...")

    nivel_actual = 0.5  # fallback basal si no hay dato
    df_hidro = _s3_read_latest_csv(f"bronze/hidro/{CUENCA}/")
    if df_hidro is not None and not df_hidro.empty:
        col_nivel = "nivel_m" if "nivel_m" in df_hidro.columns else "caudal_m3s"
        nivel_actual = float(df_hidro[col_nivel].iloc[-1])
        print(f"   -> 🌊 nivel_actual desde S3: {nivel_actual}")
    else:
        print(f"   -> ⚠️ Sin dato hidro en S3. Usando fallback {nivel_actual}")

    # === LITERAL pipeline_prediccion.py líneas 65-86: Open-Meteo ===
    tp_t0, p_acum_12h, p_acum_24h = 0.0, 0.0, 0.0
    t2m_t0 = AEMET_T2M_FALLBACK

    url_openmeteo = (
        f"https://api.open-meteo.com/v1/forecast"
        f"?latitude={OPENMETEO_LAT}&longitude={OPENMETEO_LON}"
        f"&hourly=precipitation&forecast_days=1"
    )
    response_om = hacer_peticion_robusta(url_openmeteo, timeout=10)

    if response_om is not None:
        try:
            datos_om = response_om.json()
            tp_t0 = float(datos_om["hourly"]["precipitation"][0])
            p_acum_12h = float(np.sum(datos_om["hourly"]["precipitation"][:12]))
            p_acum_24h = float(np.sum(datos_om["hourly"]["precipitation"][:24]))
            print(f"   -> 🌦️  Open-Meteo consultado con éxito. tp: {tp_t0} mm | p_acum_24h: {p_acum_24h} mm")
        except Exception as e:
            print(f"   -> ⚠️ Error al deserializar JSON de Open-Meteo ({e}). Aplicando Fallback (0.0 mm).")
    else:
        print("   -> ⚠️ API Open-Meteo caída tras reintentos. Aplicando contingencia basal (0.0 mm).")

    # t2m desde último CSV de AEMET en S3 (fallback 14.5)
    df_aemet = _s3_read_latest_csv(f"bronze/aemet_actual/{CUENCA}/")
    if df_aemet is not None and not df_aemet.empty and "ta" in df_aemet.columns:
        ta_val = df_aemet["ta"].iloc[-1]
        if pd.notna(ta_val):
            t2m_t0 = float(ta_val)
    print(f"   -> 🌡️  t2m actual: {t2m_t0} °C")

    # =========================================================================
    # [3/6 - HISTÓRICO] Lags hidrológicos desde log de predicciones en S3
    # === LITERAL pipeline_prediccion.py líneas 94-111 ===
    # =========================================================================
    print("\n📂 [3/6 - HISTÓRICO] Recuperando registros hidrológicos de control...")

    lag_1h = lag_4h = lag_8h = lag_12h = lag_24h = nivel_actual
    df_historico_log = None
    try:
        body = S3.get_object(Bucket=BUCKET, Key=LOG_KEY)["Body"].read()
        df_historico_log = pd.read_csv(io.BytesIO(body))
        n_registros = len(df_historico_log)

        if n_registros >= 1:
            lag_1h = float(df_historico_log["nivel_sensor_t0"].iloc[-1])
        lag_4h = float(df_historico_log["nivel_sensor_t0"].iloc[-4]) if n_registros >= 4 else nivel_actual
        lag_8h = float(df_historico_log["nivel_sensor_t0"].iloc[-8]) if n_registros >= 8 else nivel_actual
        lag_12h = float(df_historico_log["nivel_sensor_t0"].iloc[-12]) if n_registros >= 12 else nivel_actual
        lag_24h = float(df_historico_log["nivel_sensor_t0"].iloc[-24]) if n_registros >= 24 else nivel_actual

        print(f"   -> ✅ Histórico leído ({n_registros} muestras). Lags calculados dinámicamente.")
    except Exception as e:
        print(f"   -> ℹ️ Sin log previo o error ({e}). Inicializando primer ciclo basal.")

    # === LITERAL pipeline_prediccion.py líneas 113-115 ===
    mes_actual = fecha_actual.month
    sen_mes = float(np.sin(2 * np.pi * mes_actual / 12))
    cos_mes = float(np.cos(2 * np.pi * mes_actual / 12))

    # =========================================================================
    # [4/6 - PREPROCESAMIENTO] Vector de 13 características + StandardScaler
    # === LITERAL pipeline_prediccion.py líneas 122-128 ===
    # =========================================================================
    print("\n🛠️  [4/6 - PREPROCESAMIENTO] Transformando vector mediante StandardScaler...")

    vector_raw = np.array([[
        tp_t0, t2m_t0, nivel_actual, p_acum_12h, p_acum_24h,
        lag_1h, lag_4h, lag_8h, lag_12h, lag_24h,
        mes_actual, sen_mes, cos_mes
    ]])

    vector_scaled = _scaler.transform(vector_raw)
    print("   -> 📏 Vector de 13 características escalado con alineación matemática perfecta.")

    # =========================================================================
    # [5/6 - INFERENCIA] Bucle multi-horizonte XGB + BiLSTM 50/50
    # === LITERAL pipeline_prediccion.py líneas 135-162 ===
    # =========================================================================
    print("\n🧠 [5/6 - INFERENCIA] Evaluando el vector sobre las instancias residentes...")

    registro_prediccion = {
        "fecha_ejecucion": fecha_str,
        "nivel_sensor_t0": nivel_actual,
    }

    for h in HORIZONTES_ABREVIADOS:
        print(f"   🚀 Procesando horizonte: {h} vista...")

        model_xgb = _dict_modelos_xgb[h]
        if model_xgb is not None:
            pred_xgb = float(model_xgb.predict(vector_scaled)[0])
            print(f"      🌲 [Juez XGBoost]: {pred_xgb:.4f} m")
        else:
            pred_xgb = nivel_actual

        model_bilstm = _dict_modelos_bilstm[h]
        if model_bilstm is not None:
            vector_3d = np.reshape(vector_scaled, (vector_scaled.shape[0], 1, vector_scaled.shape[1]))
            pred_bilstm = float(model_bilstm.predict(vector_3d, verbose=0).flatten()[0])
            print(f"      🧠 [Juez BiLSTM]:  {pred_bilstm:.4f} m")
        else:
            pred_bilstm = nivel_actual

        registro_prediccion[f"pred_xgb_{h}"] = pred_xgb
        registro_prediccion[f"pred_bilstm_{h}"] = pred_bilstm
        registro_prediccion[f"pred_tribunal_{h}"] = (0.50 * pred_xgb) + (0.50 * pred_bilstm)

    # =========================================================================
    # [6/6 - PERSISTENCIA] Log histórico en S3
    # === LITERAL pipeline_prediccion.py líneas 168-176 ===
    # =========================================================================
    print("\n💾 [6/6 - PERSISTENCIA] Guardando resultados en el Data Lake...")

    df_nueva_fila = pd.DataFrame([registro_prediccion])

    if df_historico_log is not None:
        df_final_log = pd.concat([df_historico_log, df_nueva_fila], ignore_index=True)
    else:
        df_final_log = df_nueva_fila

    csv_bytes = df_final_log.to_csv(index=False).encode("utf-8")
    S3.put_object(Bucket=BUCKET, Key=LOG_KEY, Body=csv_bytes, ContentType="text/csv")

    print("\n" + "=" * 70)
    print("🏆 INFORME DE INFERENCIA EN PRODUCCIÓN COMPLETADO")
    print("=" * 70)
    for h in HORIZONTES_ABREVIADOS:
        val = registro_prediccion[f"pred_tribunal_{h}"]
        print(f"  📈 Horizonte [{h} horas vista] --> Predicción unificada: {val:.4f} metros")

    return {
        "statusCode": 200,
        "cuenca": CUENCA,
        "fecha_ejecucion": fecha_str,
        "nivel_sensor_t0": nivel_actual,
        "predicciones": {
            h: {
                "xgb": registro_prediccion[f"pred_xgb_{h}"],
                "bilstm": registro_prediccion[f"pred_bilstm_{h}"],
                "tribunal": registro_prediccion[f"pred_tribunal_{h}"],
            }
            for h in HORIZONTES_ABREVIADOS
        },
    }
