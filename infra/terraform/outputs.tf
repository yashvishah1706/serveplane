output "cluster_name" { value = aws_eks_cluster.main.name }
output "serving_role_arn" { value = aws_iam_role.serving.arn }
output "models_bucket" { value = aws_s3_bucket.models.bucket }
output "ecr_repository" { value = aws_ecr_repository.serveplane.repository_url }
