terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 5.80" }
  }
}

provider "aws" {
  region = var.region
  # Only for testing against a local AWS emulator; leave empty for a real account.
  skip_credentials_validation = var.aws_endpoint != ""
  skip_requesting_account_id  = var.aws_endpoint != ""
  skip_metadata_api_check     = var.aws_endpoint != ""
  s3_use_path_style           = var.aws_endpoint != ""
  insecure                    = var.aws_endpoint != "" # the emulator uses a self-signed certificate
  dynamic "endpoints" {
    for_each = var.aws_endpoint == "" ? [] : [1]
    content {
      s3   = var.aws_endpoint
      iam  = var.aws_endpoint
      kms  = var.aws_endpoint
      logs = var.aws_endpoint
      sts  = var.aws_endpoint
      eks  = var.aws_endpoint
      ec2  = var.aws_endpoint
      ecr  = var.aws_endpoint
    }
  }
  default_tags { tags = { app = "serveplane", env = var.env } }
}
