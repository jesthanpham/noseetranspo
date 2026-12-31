resource "aws_sns_topic" "alerts" {
  name = "${var.project}-alerts"
}

# AWS emails a confirmation link to this address; alerts start once it's clicked.
resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

resource "aws_cloudwatch_metric_alarm" "collector_errors" {
  alarm_name          = "${var.project}-collector-errors"
  alarm_description   = "The collector Lambda crashed."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.collector.function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

# Expect ~15 successful vehicle-position polls per 15 minutes. Missing data means the collector
# isn't running at all, which is the worst case, so it counts as breaching.
resource "aws_cloudwatch_metric_alarm" "collector_polls_low" {
  alarm_name          = "${var.project}-vehicle-polls-low"
  alarm_description   = "Fewer than 10 successful vehicle-position polls in 15 minutes."
  namespace           = "Transit/Collector"
  metric_name         = "PollSucceeded"
  dimensions          = { Feed = "vehicle_positions" }
  statistic           = "Sum"
  period              = 900
  evaluation_periods  = 1
  threshold           = 10
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

# The same for trip updates, where cancellation notices come from. OC Transpo drops this feed more often:
# from Dec 17 to 31, 2026 it went under 10 in 15 minutes 6 times after the first hour, against once for
# vehicle positions.
resource "aws_cloudwatch_metric_alarm" "trip_update_polls_low" {
  alarm_name          = "${var.project}-trip-update-polls-low"
  alarm_description   = "Fewer than 10 successful trip-update polls in 15 minutes."
  namespace           = "Transit/Collector"
  metric_name         = "PollSucceeded"
  dimensions          = { Feed = "trip_updates" }
  statistic           = "Sum"
  period              = 900
  evaluation_periods  = 1
  threshold           = 10
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]
}

resource "aws_cloudwatch_metric_alarm" "snapshot_errors" {
  alarm_name          = "${var.project}-snapshot-errors"
  alarm_description   = "The daily static schedule snapshot failed."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.snapshot.function_name }
  statistic           = "Sum"
  period              = 86400
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
}

resource "aws_budgets_budget" "monthly" {
  name         = "${var.project}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.alert_email]
  }
}
