"""Lambda authorizer para el endpoint de inferencia (API Gateway HTTP API).

Valida el header `x-api-key` de la petición contra el valor secreto almacenado
en SSM Parameter Store. Devuelve la respuesta simple del formato de payload 2.0
({"isAuthorized": bool}), de modo que solo el nodo de campo autorizado (que
conoce la clave) puede solicitar predicciones.

Variable de entorno:
  API_KEY_PARAM — nombre del parámetro SSM SecureString con la API key
"""
import os
import boto3

_SSM = boto3.client("ssm")
_cache = {}


def _api_key():
    if "k" not in _cache:
        nombre = os.environ["API_KEY_PARAM"]
        _cache["k"] = _SSM.get_parameter(Name=nombre, WithDecryption=True)["Parameter"]["Value"].strip()
    return _cache["k"]


def lambda_handler(event, context):
    headers = event.get("headers", {}) or {}
    # En payload 2.0 los nombres de cabecera llegan en minúsculas
    provided = headers.get("x-api-key") or headers.get("X-Api-Key")
    autorizado = bool(provided) and provided == _api_key()
    return {"isAuthorized": autorizado}
