# =====================================================================
# API Gateway HTTP API — endpoint de inferencia
#
# Expone POST /predict para que el nodo de campo (Raspberry Pi) envíe su
# caudal medido y reciba la predicción de caudal multi-horizonte.
# Protegido por un Lambda authorizer que valida el header x-api-key contra
# el secreto en SSM (/tfm/predict/api-key).
#
# Free tier: 1 millón de llamadas HTTP al mes durante los primeros 12 meses.
# =====================================================================

# --- Secreto de la API key (patrón idéntico al resto de credenciales) ---
resource "aws_ssm_parameter" "predict_api_key" {
  name        = "/tfm/predict/api-key"
  description = "API key que el nodo de campo envía en la cabecera x-api-key al endpoint de inferencia"
  type        = "SecureString"
  value       = "REPLACE_ME"

  lifecycle {
    ignore_changes  = [value]
    prevent_destroy = true
  }
}

# --- Lambda authorizer (zip, sin dependencias externas: solo boto3) ---
data "archive_file" "authorizer" {
  type        = "zip"
  source_dir  = "${local.src_dir}/authorizer"
  output_path = "${path.module}/.build/authorizer.zip"
}

resource "aws_lambda_function" "authorizer" {
  function_name    = "${local.project}-authorizer"
  description      = "Valida el header x-api-key del endpoint de inferencia contra SSM"

  tracing_config { mode = "Active" }
  role             = aws_iam_role.lambda_exec.arn
  handler          = "handler.lambda_handler"
  runtime          = "python3.11"
  filename         = data.archive_file.authorizer.output_path
  source_code_hash = data.archive_file.authorizer.output_base64sha256
  timeout          = 10

  environment {
    variables = {
      API_KEY_PARAM = aws_ssm_parameter.predict_api_key.name
    }
  }
}

# --- HTTP API ---
resource "aws_apigatewayv2_api" "predict" {
  name          = "${local.project}-predict-api"
  protocol_type = "HTTP"
  description   = "Endpoint de inferencia de caudal para el nodo de campo"
}

resource "aws_apigatewayv2_authorizer" "api_key" {
  api_id                            = aws_apigatewayv2_api.predict.id
  name                              = "api-key-authorizer"
  authorizer_type                   = "REQUEST"
  authorizer_uri                    = aws_lambda_function.authorizer.invoke_arn
  identity_sources                  = ["$request.header.x-api-key"]
  authorizer_payload_format_version = "2.0"
  enable_simple_responses           = true
}

resource "aws_apigatewayv2_integration" "predict" {
  api_id                 = aws_apigatewayv2_api.predict.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.predict.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "predict" {
  api_id             = aws_apigatewayv2_api.predict.id
  route_key          = "POST /predict"
  target             = "integrations/${aws_apigatewayv2_integration.predict.id}"
  authorization_type = "CUSTOM"
  authorizer_id      = aws_apigatewayv2_authorizer.api_key.id
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.predict.id
  name        = "$default"
  auto_deploy = true
}

# --- Permisos para que API Gateway invoque las Lambdas ---
resource "aws_lambda_permission" "predict_apigw" {
  statement_id  = "AllowAPIGatewayInvokePredict"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.predict.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.predict.execution_arn}/*/*"
}

resource "aws_lambda_permission" "authorizer_apigw" {
  statement_id  = "AllowAPIGatewayInvokeAuthorizer"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.authorizer.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.predict.execution_arn}/authorizers/*"
}

output "predict_endpoint" {
  description = "URL del endpoint de inferencia (POST /predict, cabecera x-api-key)"
  # invoke_url del stage $default termina en "/"; se recorta para no duplicar la barra.
  value = "${trimsuffix(aws_apigatewayv2_stage.default.invoke_url, "/")}/predict"
}
