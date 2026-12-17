data "aws_iam_policy_document" "scheduler_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  name               = "${var.project}-scheduler"
  assume_role_policy = data.aws_iam_policy_document.scheduler_assume.json
}

resource "aws_iam_role_policy" "scheduler" {
  role = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = "lambda:InvokeFunction"
      Resource = [aws_lambda_function.collector.arn, aws_lambda_function.snapshot.arn]
    }]
  })
}

resource "aws_scheduler_schedule" "collector" {
  name                = "${var.project}-collector-every-minute"
  schedule_expression = "rate(1 minute)"
  flexible_time_window {
    mode = "OFF"
  }
  target {
    arn      = aws_lambda_function.collector.arn
    role_arn = aws_iam_role.scheduler.arn
    retry_policy {
      maximum_retry_attempts = 0 # a retried poll would just be a late duplicate
    }
  }
}

resource "aws_scheduler_schedule" "snapshot" {
  name                         = "${var.project}-snapshot-daily"
  schedule_expression          = "cron(30 1 * * ? *)" # OC Transpo asks for downloads between midnight and 2 a.m.
  schedule_expression_timezone = "America/Toronto"
  flexible_time_window {
    mode = "OFF"
  }
  target {
    arn      = aws_lambda_function.snapshot.arn
    role_arn = aws_iam_role.scheduler.arn
  }
}
