data "aws_caller_identity" "current" {}

data "aws_iam_openid_connect_provider" "github_existing" {
  count = var.create_github_oidc_provider ? 0 : 1
  url   = "https://token.actions.githubusercontent.com"
}

resource "aws_iam_openid_connect_provider" "github_new" {
  count = var.create_github_oidc_provider ? 1 : 0

  url             = "https://token.actions.githubusercontent.com"
  client_id_list  = ["sts.amazonaws.com"]
  thumbprint_list = ["6938fd4d98bab03faadb97b34396831e3780aea1"]
}

locals {
  github_oidc_provider_arn = (
    var.create_github_oidc_provider
    ? aws_iam_openid_connect_provider.github_new[0].arn
    : data.aws_iam_openid_connect_provider.github_existing[0].arn
  )
  github_repo_subjects = distinct(compact([var.github_repo, var.github_repo_oidc_immutable]))
  tfstate_bucket_arn   = "arn:aws:s3:::clearledger-tfstate-${data.aws_caller_identity.current.account_id}"
}

# 1. Push-only role for CI on main (builds and pushes images to ClearLedger ECR repos only)
data "aws_iam_policy_document" "github_push_trust" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [local.github_oidc_provider_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = [for repo in local.github_repo_subjects : "repo:${repo}:ref:refs/heads/main"]
    }
  }
}

resource "aws_iam_role" "github_push" {
  name               = "clearledger-github-push"
  assume_role_policy = data.aws_iam_policy_document.github_push_trust.json
}

data "aws_iam_policy_document" "github_push_policy" {
  statement {
    sid       = "EcrAuthToken"
    effect    = "Allow"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }

  statement {
    sid    = "PushClearLedgerImages"
    effect = "Allow"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:BatchGetImage",
      "ecr:CompleteLayerUpload",
      "ecr:DescribeImages",
      "ecr:DescribeRepositories",
      "ecr:GetDownloadUrlForLayer",
      "ecr:InitiateLayerUpload",
      "ecr:PutImage",
      "ecr:UploadLayerPart",
    ]
    resources = [for repo in aws_ecr_repository.service : repo.arn]
  }
}

resource "aws_iam_role_policy" "github_push" {
  name   = "push-images"
  role   = aws_iam_role.github_push.id
  policy = data.aws_iam_policy_document.github_push_policy.json
}

# 2. Scoped deployment role for staging/production GitHub Environments (no PowerUserAccess)
data "aws_iam_policy_document" "github_deploy_trust" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [local.github_oidc_provider_arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values = flatten([
        for repo in local.github_repo_subjects : [
          "repo:${repo}:environment:staging",
          "repo:${repo}:environment:production",
          "repo:${repo}:environment:demo",
        ]
      ])
    }
  }
}

resource "aws_iam_role" "github_deploy" {
  name               = "clearledger-github-deploy"
  assume_role_policy = data.aws_iam_policy_document.github_deploy_trust.json
}

data "aws_iam_policy_document" "github_deploy_services" {
  statement {
    sid    = "TerraformStateBucket"
    effect = "Allow"
    actions = [
      "s3:GetObject",
      "s3:PutObject",
      "s3:DeleteObject",
      "s3:ListBucket",
      "s3:GetBucketVersioning",
    ]
    resources = [
      local.tfstate_bucket_arn,
      "${local.tfstate_bucket_arn}/*",
    ]
  }

  statement {
    sid    = "ClearLedgerArtifactBuckets"
    effect = "Allow"
    actions = [
      "s3:*",
    ]
    resources = [
      "arn:aws:s3:::clearledger-*-artifacts-*",
      "arn:aws:s3:::clearledger-*-artifacts-*/*",
    ]
  }

  statement {
    sid    = "ClearLedgerManagedAwsServices"
    effect = "Allow"
    actions = [
      "acm:*",
      "application-autoscaling:*",
      "cloudfront:*",
      "cloudwatch:*",
      "ec2:*",
      "ecr:Describe*",
      "ecr:Get*",
      "ecr:List*",
      "ecs:*",
      "elasticache:*",
      "elasticloadbalancing:*",
      "logs:*",
      "rds:*",
      "route53:*",
      "secretsmanager:*",
      "servicediscovery:*",
      "sqs:*",
      "sts:GetCallerIdentity",
      "tag:GetResources",
    ]
    resources = ["*"]
  }
}

data "aws_iam_policy_document" "github_deploy_iam_bounded" {
  statement {
    sid    = "ManageClearLedgerEnvRolesOnly"
    effect = "Allow"
    actions = [
      "iam:AttachRolePolicy",
      "iam:CreateRole",
      "iam:DeleteRole",
      "iam:DeleteRolePolicy",
      "iam:DetachRolePolicy",
      "iam:GetRole",
      "iam:GetRolePolicy",
      "iam:ListAttachedRolePolicies",
      "iam:ListInstanceProfilesForRole",
      "iam:ListRolePolicies",
      "iam:PassRole",
      "iam:PutRolePolicy",
      "iam:TagRole",
      "iam:UntagRole",
      "iam:UpdateAssumeRolePolicy",
    ]
    resources = [
      "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/clearledger-demo-*",
      "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/clearledger-staging-*",
      "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/clearledger-production-*",
    ]
  }

  statement {
    sid    = "CreateRequiredServiceLinkedRoles"
    effect = "Allow"
    actions = [
      "iam:CreateServiceLinkedRole",
    ]
    resources = [
      "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/aws-service-role/ecs.amazonaws.com/*",
      "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/aws-service-role/elasticache.amazonaws.com/*",
      "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/aws-service-role/rds.amazonaws.com/*",
      "arn:aws:iam::${data.aws_caller_identity.current.account_id}:role/aws-service-role/elasticloadbalancing.amazonaws.com/*",
    ]
  }
}

resource "aws_iam_role_policy" "github_deploy_services" {
  name   = "clearledger-services"
  role   = aws_iam_role.github_deploy.id
  policy = data.aws_iam_policy_document.github_deploy_services.json
}

resource "aws_iam_role_policy" "github_deploy_iam" {
  name   = "environment-roles"
  role   = aws_iam_role.github_deploy.id
  policy = data.aws_iam_policy_document.github_deploy_iam_bounded.json
}
