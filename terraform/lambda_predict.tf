# Lambda de inferencia (contenedor Docker en ECR)
#
# Construcción y push de la imagen NO la gestiona Terraform — se hace
# fuera con un script:
#
#   cd terraform/src/predict
#   docker build -t tfm-caudales-predict:latest .
#   aws ecr get-login-password --region eu-south-2 | \
#       docker login --username AWS --password-stdin <accountId>.dkr.ecr.eu-south-2.amazonaws.com
#   docker tag tfm-caudales-predict:latest <accountId>.dkr.ecr.eu-south-2.amazonaws.com/tfm-caudales-predict:latest
#   docker push <accountId>.dkr.ecr.eu-south-2.amazonaws.com/tfm-caudales-predict:latest
#
# Después: terraform apply
# Terraform detecta el cambio porque image_uri usa el digest, no el tag.

data "aws_ecr_image" "predict_latest" {
  repository_name = aws_ecr_repository.predict.name
  image_tag       = "latest"
  depends_on      = [aws_ecr_repository.predict]
}

resource "aws_lambda_function" "predict" {
  function_name = "${local.project}-predict"
  description   = "Inferencia XGBoost base (V1) sobre los últimos datos del Data Lake"

  tracing_config { mode = "Active" }
  role          = aws_iam_role.lambda_exec.arn
  package_type  = "Image"

  # Usar el digest (no el tag :latest) hace que Terraform detecte
  # automáticamente cambios cuando se sube una nueva imagen y actualice
  # la Lambda en el siguiente apply.
  image_uri = "${aws_ecr_repository.predict.repository_url}@${data.aws_ecr_image.predict_latest.id}"

  timeout     = 120  # margen para el arranque en frío (carga de TensorFlow + modelos)
  memory_size = 3008 # más memoria = más CPU = arranque más rápido

  environment {
    variables = {
      BUCKET_NAME = aws_s3_bucket.data_lake.id
      CUENCA      = "urumea"
    }
  }
}

# El endpoint HTTP de inferencia se expone mediante API Gateway HTTP API
# (ver api_gateway.tf): POST /predict, protegido por un Lambda authorizer
# que valida la cabecera x-api-key. El nodo de campo (Raspberry Pi) envía
# su caudal medido y recibe la predicción de caudal multi-horizonte.
# La invocación directa (aws lambda invoke) sigue disponible para la web local.
