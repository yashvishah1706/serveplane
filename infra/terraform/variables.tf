variable "env" {
  type = string
  validation {
    condition     = contains(["dev", "uat", "prod"], var.env)
    error_message = "env must be dev, uat or prod."
  }
}
variable "region" {
  type    = string
  default = "us-east-1"
}
variable "account_id" { type = string }
variable "vpc_cidr" {
  type    = string
  default = "10.40.0.0/16"
}
variable "bedrock_model_id" {
  type    = string
  default = "anthropic.claude-3-5-haiku-20241022-v1:0"
}
variable "admin_cidrs" {
  description = "Networks allowed to reach the cluster API (the endpoint is private plus these)."
  type        = list(string)
  default     = []
}
variable "aws_endpoint" {
  description = "Testing only: a local AWS emulator address."
  type        = string
  default     = ""
}
