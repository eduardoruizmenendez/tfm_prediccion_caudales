# Pipeline Híbrido para la Predicción de Caudal de Ríos y Alerta Temprana 

Este repositorio contiene el código fuente y la configuración de infraestructura del Trabajo de Fin de Máster (TFM) del Máster Universitario en Inteligencia Artificial de la UNIR. El proyecto implementa un Sistema de Alerta Temprana (SAT) híbrido descentralizado distribuido en tres capas funcionales para la supervisión y pronóstico de niveles hídricos durante episodios climáticos severos (como eventos DANA).

## Arquitectura General del Sistema

El sistema mitiga la fragilidad operativa de los entornos 100% centralizados (en la nube) mediante un enfoque híbrido:

1. **Capa Cloud (AWS):** Ingesta masiva de datos multifuente (Copernicus, AEMET, Open-Meteo), procesamiento serverless, almacenamiento en Data Lake estructurado y ejecución de un "Tribunal de Modelos" (Ensemble XGBoost + BiLSTM) para predicciones continuas multivariables a largo plazo (t+1 a t+24 horas).
2. **Capa Edge (Periferia):** Un nodo de campo autónomo basado en Raspberry Pi 5 que interactúa con un transductor ultrasónico industrial MaxBotix MB1010. Ejecuta un motor ligero de inferencia local (Random Forest Classifier) optimizado en TinyML para clasificar el riesgo en tiempo real de forma aislada, garantizando operatividad total aun si colapsan las redes de comunicación externas (WAN).

---

## Stack Tecnológico

### Capa Nube (Cloud)
* **Proveedor:** Amazon Web Services (AWS) - Región de Madrid (eu-south-2)
* **Cómputo:** AWS Lambda (Modelos encapsulados en imágenes Docker en Amazon ECR)
* **Almacenamiento:** Amazon S3 (Medallion Architecture: Zonas Bronce, Plata y Oro)
* **Orquestación y Mensajería:** Amazon EventBridge Scheduler, Amazon SNS, API Gateway
* **Infraestructura como Código (IaC):** Terraform

### Capa Periférica (Edge)
* **Hardware:** Raspberry Pi 5, Transductor ultrasónico MaxBotix MB1010 LV-Sonar-EZ1
* **Framework Backend:** FastAPI (Servidor ASGI Uvicorn)
* **Base de Datos Local:** SQLite (Modo Write-Ahead Logging - WAL)
* **Librerías Clave:** Asyncio, Httpx, Lgpio, Scikit-Learn

---

## Estructura del Repositorio Edge

El código del nodo periférico se estructura bajo el principio de segmentación de responsabilidades:

* `main.py`: Orquestador principal e inicio del ciclo de vida (lifespan) de la aplicación.
* `core/`: Configuración del sistema y serialización transaccional del esquema `config.xml`.
* `hardware/`: Abstracción física del sensor ultrasónico (`sensor.py`) y captura de pulsos PWM en hilos nativos.
* `ai/`: Motor de Inteligencia Artificial local (`engine.py`) basado en el binario serializado `modelo_caudal.pkl`.
* `api/`: Exposición de endpoints REST y enrutamiento dinámico mediante `APIRouter` de FastAPI.

---

## Métricas de Rendimiento (Benchmarking)

### Tribunal de Modelos en la Nube (Ensemble 50% XGBoost / 50% BiLSTM)
* **Horizonte t+1 hora:** $R^2 = 0.98$
* **Horizonte t+4 horas:** $R^2 = 0.92$
* **Horizonte t+8 horas:** $R^2 = 0.69$

### Inferencia en el Borde (Edge AI)
* **Tiempo de inferencia local (Random Forest):** < 1 ms (ejecución multidimensional paralela).
* **Disponibilidad operativa ante aislamiento de red:** 100% autónomo mediante WebSockets y alertas GPIO locales directas.
<img width="1725" height="1160" alt="image" src="https://github.com/user-attachments/assets/324586c7-b53b-4ee0-8d6a-fba6a2a8c4df" />
