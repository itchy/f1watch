# Logging and failure alerts for the scrape/publish Lambda.

resource "aws_cloudwatch_log_group" "scrape_publish" {
  count = var.enable_scrape_publish_lambda ? 1 : 0

  name              = "/aws/lambda/${var.scrape_lambda_function_name}"
  retention_in_days = 30
}

resource "aws_iam_role_policy" "scrape_publish_logs" {
  count = var.enable_scrape_publish_lambda ? 1 : 0

  name = "scrape-f1-data-logs"
  role = element(reverse(split("/", var.lambda_role_arn)), 0)
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.scrape_publish[0].arn}:*"
      }
    ]
  })
}

resource "aws_cloudwatch_log_metric_filter" "scrape_publish_success" {
  count = var.enable_scrape_publish_lambda ? 1 : 0

  name           = "scrape-f1-data-success"
  log_group_name = aws_cloudwatch_log_group.scrape_publish[0].name
  pattern        = "SCRAPE_PUBLISH_OK"

  metric_transformation {
    name      = "ScrapeSuccess"
    namespace = "F1Watch"
    value     = "1"
  }
}

resource "aws_sns_topic" "alerts" {
  name = "f1watch-alerts"
}

resource "aws_sns_topic_subscription" "alerts_email" {
  count = var.alert_email != "" ? 1 : 0

  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

# Alerts on missing successes, so it also catches the schedule or logging stopping.
resource "aws_cloudwatch_metric_alarm" "scrape_publish_stale" {
  count = var.enable_scrape_publish_lambda ? 1 : 0

  alarm_name          = "f1watch-data-stale"
  alarm_description   = "No successful F1 scrape for 3 hours, so f1.itchy7.com is serving old data. See log group /aws/lambda/${var.scrape_lambda_function_name}."
  namespace           = "F1Watch"
  metric_name         = "ScrapeSuccess"
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 3
  comparison_operator = "LessThanThreshold"
  threshold           = 1
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.alerts.arn]
  ok_actions          = [aws_sns_topic.alerts.arn]

  depends_on = [aws_cloudwatch_log_metric_filter.scrape_publish_success]
}
