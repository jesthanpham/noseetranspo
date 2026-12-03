output "raw_bucket" {
  value = aws_s3_bucket.raw.bucket
}

output "ecr_repository_url" {
  value = aws_ecr_repository.lambda.repository_url
}

output "github_role_arn" {
  value = aws_iam_role.github.arn
}
