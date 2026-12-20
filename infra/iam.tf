resource "aws_iam_role" "private_activity_lambda" {
  name = "${local.name_prefix}-private-activity-lambda"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action = "sts:AssumeRole"
      Effect = "Allow"
      Principal = {
        Service = "lambda.amazonaws.com"
      }
    }]
  })

  tags = var.tags
}

resource "aws_iam_role_policy_attachment" "private_activity_lambda_basic" {
  role       = aws_iam_role.private_activity_lambda.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "private_activity_dynamodb" {
  name = "${local.name_prefix}-private-activity-dynamodb"
  role = aws_iam_role.private_activity_lambda.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = [
        "dynamodb:BatchWriteItem",
        "dynamodb:GetItem",
        "dynamodb:PutItem",
        "dynamodb:UpdateItem",
        "dynamodb:Query"
      ]
      Resource = aws_dynamodb_table.activity_records.arn
    }]
  })
}

resource "aws_iam_role" "public_stats_lambda" {
  name = "${local.name_prefix}-public-stats-lambda"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Action = "sts:AssumeRole"
        Effect = "Allow"
        Principal = {
          Service = "lambda.amazonaws.com"
        }
      }
    ]
  })
}

resource "aws_iam_role" "private_stats_lambda" {
  name = "${local.name_prefix}-private-stats-lambda"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Action = "sts:AssumeRole"
        Effect = "Allow"
        Principal = {
          Service = "lambda.amazonaws.com"
        }
      }
    ]
  })
}

resource "aws_iam_role_policy_attachment" "public_stats_basic" {
  role       = aws_iam_role.public_stats_lambda.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy_attachment" "private_stats_basic" {
  role       = aws_iam_role.private_stats_lambda.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "public_stats_dynamodb" {
  name = "${local.name_prefix}-public-stats-dynamodb"
  role = aws_iam_role.public_stats_lambda.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:Scan"
        ]
        Resource = aws_dynamodb_table.singleton_stats.arn
      }
    ]
  })
}

resource "aws_iam_role_policy" "private_stats_dynamodb" {
  name = "${local.name_prefix}-private-stats-dynamodb"
  role = aws_iam_role.private_stats_lambda.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:Scan",
          "dynamodb:PutItem",
          "dynamodb:UpdateItem"
        ]
        Resource = aws_dynamodb_table.singleton_stats.arn
      }
    ]
  })
}

resource "aws_iam_role" "recompute_stats_lambda" {
  name = "${local.name_prefix}-recompute-stats-lambda"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action = "sts:AssumeRole"
      Effect = "Allow"
      Principal = {
        Service = "lambda.amazonaws.com"
      }
    }]
  })

  tags = var.tags
}

resource "aws_iam_role_policy_attachment" "recompute_stats_lambda_basic" {
  role       = aws_iam_role.recompute_stats_lambda.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "recompute_stats_dynamodb" {
  name = "${local.name_prefix}-recompute-stats-dynamodb"
  role = aws_iam_role.recompute_stats_lambda.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ReadActivityTable"
        Effect = "Allow"
        Action = [
          "dynamodb:Query"
        ]
        Resource = aws_dynamodb_table.activity_records.arn
      },
      {
        # Game results parsed by an older parser are re-parsed and rewritten
        # before game stats are computed, with conditional writes. A result
        # whose date changed moves in a transaction (a Put and a Delete).
        Sid    = "RewriteStaleGameResults"
        Effect = "Allow"
        Action = [
          "dynamodb:DeleteItem",
          "dynamodb:GetItem",
          "dynamodb:PutItem"
        ]
        Resource = aws_dynamodb_table.activity_records.arn
      },
      {
        Sid    = "ReadWriteStatsTable"
        Effect = "Allow"
        Action = [
          # Scan and DeleteItem remove games.* stats a recompute no longer
          # produces.
          "dynamodb:DeleteItem",
          "dynamodb:GetItem",
          "dynamodb:PutItem",
          "dynamodb:Scan",
          "dynamodb:UpdateItem"
        ]
        Resource = aws_dynamodb_table.singleton_stats.arn
      }
    ]
  })
}

resource "aws_iam_role" "mcp_games_lambda" {
  name = "${local.name_prefix}-mcp-games-lambda"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Action = "sts:AssumeRole"
      Effect = "Allow"
      Principal = {
        Service = "lambda.amazonaws.com"
      }
    }]
  })

  tags = var.tags
}

resource "aws_iam_role_policy_attachment" "mcp_games_lambda_basic" {
  role       = aws_iam_role.mcp_games_lambda.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}

resource "aws_iam_role_policy" "mcp_games" {
  name = "${local.name_prefix}-mcp-games"
  role = aws_iam_role.mcp_games_lambda.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        # Conditional writes, plus the transactional move recompute's
        # re-parse uses when a result's date changes.
        Sid    = "ReadWriteGameResults"
        Effect = "Allow"
        Action = [
          "dynamodb:DeleteItem",
          "dynamodb:GetItem",
          "dynamodb:PutItem",
          "dynamodb:Query"
        ]
        Resource = aws_dynamodb_table.activity_records.arn
      },
      {
        # The recompute tool writes Ben's private games.* stats and deletes
        # ones it no longer produces.
        Sid    = "WriteGameStats"
        Effect = "Allow"
        Action = [
          "dynamodb:DeleteItem",
          "dynamodb:GetItem",
          "dynamodb:PutItem",
          "dynamodb:Scan"
        ]
        Resource = aws_dynamodb_table.singleton_stats.arn
      },
      {
        Sid      = "ReadPathSecret"
        Effect   = "Allow"
        Action   = ["ssm:GetParameter"]
        Resource = aws_ssm_parameter.mcp_path_secret.arn
      },
      {
        Sid      = "DecryptPathSecret"
        Effect   = "Allow"
        Action   = ["kms:Decrypt"]
        Resource = data.aws_kms_alias.ssm.target_key_arn
      }
    ]
  })
}
