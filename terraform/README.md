# Infraestructura cloud (Terraform)

Capa cloud del pipeline de predicción de **caudal** del río, desplegada en AWS,
región `eu-south-2` (Madrid). Alcance actual: cuenca del **Urumea** (con caudal
aforado real). La extensión a cuencas sin aforo directo, como el Besaya, queda
planteada como línea de trabajo futura (curva de gasto).

## Arquitectura

![Arquitectura cloud en cinco capas](docs/arquitectura_cloud.png)

La arquitectura se organiza en cinco capas: ingesta, almacenamiento (Data Lake),
procesamiento, inteligencia artificial e interacción. El siguiente diagrama detalla
los componentes de software y el flujo de una petición de predicción:

![Software y componentes](docs/software_componentes.png)

## Recursos provisionados

| Tipo | Nombre | Propósito |
|---|---|---|
| S3 bucket | `tfm-caudales-{accountId}` | Data Lake (`bronze/ silver/ gold/ models/`) |
| SSM Parameter Store | `/tfm/aemet/*`, `/tfm/euskalmet/*`, `/tfm/copernicus/*`, `/tfm/predict/api-key` | Credenciales de APIs y clave del endpoint |
| IAM Role | `tfm-caudales-lambda-exec` | Identidad común de las Lambdas |
| IAM Role | `tfm-caudales-scheduler-invoke` | Identidad de EventBridge |
| ECR repository | `tfm-caudales-predict` | Imagen Docker de la Lambda de inferencia |
| Lambda (zip) | `tfm-caudales-openmeteo` | Ingesta horaria de precipitación (Open-Meteo) |
| Lambda (zip) | `tfm-caudales-aemet-actual` | Ingesta horaria de temperatura (AEMET, estación 1024E) |
| Lambda (zip) | `tfm-caudales-hidro-actual` | Ingesta horaria de caudal (Euskalmet, C0F0 Ereñozu) |
| Lambda (zip) | `tfm-caudales-hidro-historico` | Ingesta one-shot del histórico de caudal |
| Lambda (container) | `tfm-caudales-copernicus` | Ingesta mensual de ERA5-Land (Copernicus) |
| Lambda (zip) | `tfm-caudales-dataset` | Feature engineering → `gold/` (matriz de caudal) |
| Lambda (container) | `tfm-caudales-predict` | Inferencia ensemble XGBoost + BiLSTM (caudal) |
| Lambda (zip) | `tfm-caudales-authorizer` | Autorización del endpoint (valida `x-api-key`) |
| API Gateway (HTTP API) | `tfm-caudales-predict-api` | Endpoint `POST /predict` para el nodo de campo |
| EventBridge Scheduler | crons horario y diario | Disparadores temporales de la ingesta |

## Endpoint de inferencia

El nodo de campo (Raspberry Pi) obtiene la previsión de caudal mediante una petición
HTTP contra API Gateway:

```
POST https://<api-id>.execute-api.eu-south-2.amazonaws.com/predict
Header:  x-api-key: <clave>
Body:    { "caudal_actual": 12.5 }
```

La respuesta contiene la predicción de caudal (m³/s) para los cinco horizontes:

```json
{
  "cuenca": "urumea",
  "caudal_sensor_t0": 12.5,
  "unidad": "m3/s",
  "predicciones": {
    "t+1":  { "xgb": ..., "bilstm": ..., "tribunal": ... },
    "t+4":  { ... }, "t+8": { ... }, "t+12": { ... }, "t+24": { ... }
  }
}
```

Un **Lambda authorizer** valida la cabecera `x-api-key` contra el secreto en SSM
(`/tfm/predict/api-key`), de modo que solo el nodo autorizado puede consultar.
Cada petición se registra en `silver/inferencias/` (entrada del sensor + predicción)
como base del **bucle de retroalimentación** para el reentrenamiento.

## Modelo de datos y entrenamiento

- **Data Lake (Medallion)**: `bronze/` (crudo por API), `silver/` (curado + inferencias),
  `gold/` (matriz de características lista para entrenar).
- La variable objetivo es el **caudal** (`caudal_m3s`). El histórico de caudal del
  Urumea procede de Euskalmet y la climatología histórica de Copernicus ERA5-Land.
- El **entrenamiento** se realiza en **Google Colab** (los 10 modelos por cuenca:
  5 horizontes × {XGBoost, BiLSTM}) y los artefactos se suben a `models/urumea/current/`,
  que actúa como registro de modelos consumido por la Lambda de inferencia.

## Despliegue paso a paso

### 1 · Empaquetar dependencias de las Lambdas zip

```bash
./build.sh
```

### 2 · `terraform init` y plan

```bash
terraform init
terraform plan
```

### 3 · Construir y subir la imagen de inferencia a ECR

```bash
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
REGION=eu-south-2
REPO="$ACCOUNT.dkr.ecr.$REGION.amazonaws.com/tfm-caudales-predict"

terraform apply -target=aws_ecr_repository.predict   # primera vez
aws ecr get-login-password --region $REGION | \
    docker login --username AWS --password-stdin "$ACCOUNT.dkr.ecr.$REGION.amazonaws.com"
cd src/predict && docker build -t tfm-caudales-predict:latest . \
    && docker tag tfm-caudales-predict:latest "$REPO:latest" \
    && docker push "$REPO:latest" && cd ../..
```

### 4 · Apply completo

```bash
terraform apply
```

### 5 · Rellenar los secretos en SSM

Tras el primer apply los parámetros tienen valor placeholder `REPLACE_ME`
(`lifecycle.ignore_changes` impide que Terraform los pise después):

```bash
aws ssm put-parameter --name "/tfm/aemet/api-key"       --value "TU_CLAVE_AEMET" --type SecureString --overwrite
aws ssm put-parameter --name "/tfm/euskalmet/private-key" --value "file://./euskalmet_private.pem" --type SecureString --overwrite
aws ssm put-parameter --name "/tfm/euskalmet/email"     --value "tu-email@dominio.tld" --type String --overwrite
aws ssm put-parameter --name "/tfm/predict/api-key"     --value "$(openssl rand -hex 24)" --type SecureString --overwrite
```

### 6 · Verificación del endpoint

```bash
URL=$(terraform output -raw predict_endpoint)
KEY=$(aws ssm get-parameter --name /tfm/predict/api-key --with-decryption --query Parameter.Value --output text)
curl -s -X POST "$URL" -H "x-api-key: $KEY" -H "Content-Type: application/json" \
     -d '{"caudal_actual": 12.5}' | python3 -m json.tool
```

## Flujo de datos

```
EventBridge (horario)  ─► lambda openmeteo / aemet_actual / hidro_actual ─► bronze/...
EventBridge (mensual)  ─► lambda copernicus                              ─► bronze/era5/...
EventBridge (diario)   ─► lambda dataset ───────────────────────────────► gold/urumea/ (matriz de caudal)

Google Colab           ─── lee gold/, entrena, sube ────────────────────► models/urumea/current/
                                                                                │
Nodo de campo ─POST /predict (x-api-key)─► API Gateway ─► lambda predict ◄───────┘
                                                              │  │
                              silver/inferencias/  ◄──────────┘  └──► respuesta JSON (caudal t+1..t+24)
```

## Seguridad y gobierno

- Roles IAM de mínimo privilegio; secretos en SSM `SecureString` cifrados con KMS,
  desreferenciados en tiempo de ejecución (nunca en el código ni en las imágenes).
- El endpoint de inferencia está protegido por un authorizer con clave (`x-api-key`).
- Observabilidad vía CloudWatch.

## Líneas de trabajo futuro

- Extensión a la cuenca del **Besaya** derivando el caudal del nivel mediante una
  curva de gasto calibrada con los aforos del Anuario del CEDEX.
- **Reentrenamiento automático** disparado por deriva del modelo, a partir de los
  registros de `silver/inferencias/`.
- Migración de la capa de transporte a **MQTT sobre AWS IoT Core** y **LoRaWAN** para
  el despliegue de campo.

## Coste estimado

Con Free Tier vigente ≈ 0 USD/mes. En estado estacionario sin Free Tier, del orden de
céntimos al mes (S3 ~1 GiB, ECR, y Lambda/EventBridge/API Gateway/SSM/CloudWatch dentro
de las cuotas *Always Free* o del tramo gratuito de 12 meses).
