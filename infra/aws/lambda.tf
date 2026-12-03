data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "lambda" {
  name               = "${var.project}-lambda"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

resource "aws_iam_role_policy_attachment" "lambda_logs" {
  role       = aws_iam_role.lambda.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

data "aws_iam_policy_document" "lambda" {
  statement {
    actions   = ["s3:PutObject", "s3:GetObject"]
    resources = ["${aws_s3_bucket.raw.arn}/*"]
  }
  statement {
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.raw.arn]
  }
  statement {
    actions   = ["ssm:GetParameter"]
    resources = [aws_ssm_parameter.api_key.arn]
  }
  statement {
    actions   = ["cloudwatch:PutMetricData"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "cloudwatch:namespace"
      values   = ["Transit/Collector"]
    }
  }
}

resource "aws_iam_role_policy" "lambda" {
  role   = aws_iam_role.lambda.id
  policy = data.aws_iam_policy_document.lambda.json
}

locals {
  image_uri = "${aws_ecr_repository.lambda.repository_url}:${var.image_tag}"
}

resource "aws_cloudwatch_log_group" "collector" {
  name              = "/aws/lambda/${var.project}-collector"
  retention_in_days = 14
}

resource "aws_cloudwatch_log_group" "snapshot" {
  name              = "/aws/lambda/${var.project}-snapshot"
  retention_in_days = 14
}

resource "aws_lambda_function" "collector" {
  function_name = "${var.project}-collector"
  role          = aws_iam_role.lambda.arn
  package_type  = "Image"
  image_uri     = local.image_uri
  timeout       = 30
  memory_size   = 256
  image_config {
    command = ["transit.collector.handler"]
  }
  environment {
    variables = {
      FEEDS      = jsonencode(var.feeds)
      RAW_BUCKET = aws_s3_bucket.raw.bucket
    }
  }
  depends_on = [aws_cloudwatch_log_group.collector]
  lifecycle {
    ignore_changes = [image_uri] # the deploy workflow updates the image
  }
}

resource "aws_lambda_function" "snapshot" {
  function_name = "${var.project}-snapshot"
  role          = aws_iam_role.lambda.arn
  package_type  = "Image"
  image_uri     = local.image_uri
  timeout       = 120
  memory_size   = 512
  image_config {
    command = ["transit.snapshot.snapshot_handler"]
  }
  environment {
    variables = {
      RAW_BUCKET      = aws_s3_bucket.raw.bucket
      STATIC_GTFS_URL = var.static_gtfs_url
    }
  }
  depends_on = [aws_cloudwatch_log_group.snapshot]
  lifecycle {
    ignore_changes = [image_uri]
  }
}
