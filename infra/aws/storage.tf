resource "aws_s3_bucket" "raw" {
  bucket = "${var.project}-raw-${data.aws_caller_identity.me.account_id}"
}

resource "aws_s3_bucket_public_access_block" "raw" {
  bucket                  = aws_s3_bucket.raw.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Raw files are never meant to change. This keeps the old copy if one is overwritten or deleted by mistake.
resource "aws_s3_bucket_versioning" "raw" {
  bucket = aws_s3_bucket.raw.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_ecr_repository" "lambda" {
  name                 = "${var.project}-lambda"
  image_tag_mutability = "MUTABLE"
}

resource "aws_ecr_lifecycle_policy" "lambda" {
  repository = aws_ecr_repository.lambda.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Keep the last 10 images"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 10 }
      action       = { type = "expire" }
    }]
  })
}

# The value is set by hand (aws ssm put-parameter --overwrite), never in code or state history.
resource "aws_ssm_parameter" "api_key" {
  name  = "/transit/octranspo_api_key"
  type  = "SecureString"
  value = "set-me"
  lifecycle {
    ignore_changes = [value]
  }
}
