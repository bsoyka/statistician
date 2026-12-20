resource "aws_lambda_function" "public_stats" {
  function_name = "${local.name_prefix}-public-stats"
  role          = aws_iam_role.public_stats_lambda.arn
  handler       = "handler.lambda_handler"
  runtime       = "python3.14"

  filename         = data.archive_file.lambda_zip["public_stats"].output_path
  source_code_hash = data.archive_file.lambda_zip["public_stats"].output_base64sha256

  environment {
    variables = {
      STATS_TABLE = aws_dynamodb_table.singleton_stats.name
    }
  }
}

resource "aws_lambda_function" "public_facts" {
  function_name = "${local.name_prefix}-public-facts"
  role          = aws_iam_role.public_stats_lambda.arn
  handler       = "handler.lambda_handler"
  runtime       = "python3.14"

  filename         = data.archive_file.lambda_zip["public_facts"].output_path
  source_code_hash = data.archive_file.lambda_zip["public_facts"].output_base64sha256

  environment {
    variables = {
      STATS_TABLE = aws_dynamodb_table.singleton_stats.name
    }
  }
}

resource "aws_lambda_function" "private_stats" {
  function_name = "${local.name_prefix}-private-stats"
  role          = aws_iam_role.private_stats_lambda.arn
  handler       = "handler.lambda_handler"
  runtime       = "python3.14"

  filename         = data.archive_file.lambda_zip["private_stats"].output_path
  source_code_hash = data.archive_file.lambda_zip["private_stats"].output_base64sha256

  environment {
    variables = {
      STATS_TABLE = aws_dynamodb_table.singleton_stats.name
    }
  }
}

resource "aws_lambda_function" "private_volunteer" {
  function_name = "${local.name_prefix}-private-volunteer"
  role          = aws_iam_role.private_activity_lambda.arn
  handler       = "handler.lambda_handler"
  runtime       = "python3.14"

  filename         = data.archive_file.lambda_zip["private_volunteer"].output_path
  source_code_hash = data.archive_file.lambda_zip["private_volunteer"].output_base64sha256

  environment {
    variables = {
      ACTIVITY_TABLE = aws_dynamodb_table.activity_records.name
    }
  }
}

resource "aws_lambda_function" "private_ctl" {
  function_name = "${local.name_prefix}-private-ctl"
  role          = aws_iam_role.private_activity_lambda.arn
  handler       = "handler.lambda_handler"
  runtime       = "python3.14"

  filename         = data.archive_file.lambda_zip["private_ctl"].output_path
  source_code_hash = data.archive_file.lambda_zip["private_ctl"].output_base64sha256

  environment {
    variables = {
      ACTIVITY_TABLE = aws_dynamodb_table.activity_records.name
    }
  }
}

resource "aws_lambda_function" "private_solves" {
  function_name = "${local.name_prefix}-private-solves"
  role          = aws_iam_role.private_activity_lambda.arn
  handler       = "handler.lambda_handler"
  runtime       = "python3.14"

  filename         = data.archive_file.lambda_zip["private_solves"].output_path
  source_code_hash = data.archive_file.lambda_zip["private_solves"].output_base64sha256

  environment {
    variables = {
      ACTIVITY_TABLE = aws_dynamodb_table.activity_records.name
    }
  }

  # Batch imports do a range Query plus BatchWriteItem calls proportional to
  # the export size. 30s is the ceiling an API Gateway HTTP API integration
  # will wait for anyway; the extra memory is really for the extra CPU that
  # comes with it, which the 128 MB default was short on.
  timeout     = 30
  memory_size = 512
}

resource "aws_lambda_function" "private_games" {
  function_name = "${local.name_prefix}-private-games"
  role          = aws_iam_role.private_activity_lambda.arn
  handler       = "handler.lambda_handler"
  runtime       = "python3.14"

  filename         = data.archive_file.lambda_zip["private_games"].output_path
  source_code_hash = data.archive_file.lambda_zip["private_games"].output_base64sha256

  environment {
    variables = {
      ACTIVITY_TABLE = aws_dynamodb_table.activity_records.name
    }
  }

  # Same reasoning as private_solves: a batch backfill parses every record and
  # does a range Query per game plus BatchWriteItem calls.
  timeout     = 30
  memory_size = 512
}

resource "aws_lambda_function" "recompute_stats" {
  function_name = "${local.name_prefix}-recompute-stats"
  role          = aws_iam_role.recompute_stats_lambda.arn
  handler       = "handler.lambda_handler"
  runtime       = "python3.14"

  filename         = data.archive_file.lambda_zip["recompute_stats"].output_path
  source_code_hash = data.archive_file.lambda_zip["recompute_stats"].output_base64sha256

  environment {
    variables = {
      ACTIVITY_TABLE = aws_dynamodb_table.activity_records.name
      STATS_TABLE    = aws_dynamodb_table.singleton_stats.name
    }
  }

  # Game stats add a couple hundred put_stat calls (a GetItem and PutItem
  # each) on top of the outside API requests.
  timeout = 60
}

resource "aws_lambda_function" "mcp_games" {
  function_name = "${local.name_prefix}-mcp-games"
  role          = aws_iam_role.mcp_games_lambda.arn
  handler       = "handler.lambda_handler"
  runtime       = "python3.14"

  filename         = data.archive_file.lambda_zip["mcp_games"].output_path
  source_code_hash = data.archive_file.lambda_zip["mcp_games"].output_base64sha256

  environment {
    variables = {
      ACTIVITY_TABLE       = aws_dynamodb_table.activity_records.name
      STATS_TABLE          = aws_dynamodb_table.singleton_stats.name
      MCP_SECRET_PARAMETER = aws_ssm_parameter.mcp_path_secret.name
    }
  }

  # 30s is all API Gateway waits anyway; log_results and recompute are the
  # slow tools.
  timeout     = 30
  memory_size = 512
}
