#!/usr/bin/env bash
# Creates or updates everything in aws/template.yaml. Run it from the repository root, in
# AWS CloudShell (signed in already, with no key to copy) or with the AWS CLI signed in:
#
#   bash aws/deploy.sh GOOGLE_SERVICE_ACCOUNT_ID ALERT_EMAIL
#
# It prints the changes and asks before it makes them. To remove it all:
#   aws cloudformation delete-stack --stack-name work-order-agent
set -euo pipefail

GOOGLE_ID="${1:?Usage: bash aws/deploy.sh GOOGLE_SERVICE_ACCOUNT_ID ALERT_EMAIL}"
EMAIL="${2:?Usage: bash aws/deploy.sh GOOGLE_SERVICE_ACCOUNT_ID ALERT_EMAIL}"
# CloudShell sets AWS_REGION to the region it was opened in.
REGION="${AWS_REGION:-us-east-2}"
STACK="work-order-agent"

aws_account="$(aws sts get-caller-identity --query Account --output text)"
bucket="work-order-agent-deploy-$aws_account"
echo "AWS account $aws_account, region $REGION"

# The function's code goes through a bucket. New buckets are private by default.
if ! aws s3api head-bucket --bucket "$bucket" --region "$REGION" 2>/dev/null; then
  aws s3 mb "s3://$bucket" --region "$REGION"
fi

packaged="$(mktemp)"
trap 'rm -f "$packaged"' EXIT
aws cloudformation package --template-file aws/template.yaml --s3-bucket "$bucket" \
  --region "$REGION" --output-template-file "$packaged" >/dev/null

deploy() {
  aws cloudformation deploy --template-file "$packaged" --stack-name "$STACK" \
    --region "$REGION" --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset \
    --parameter-overrides "GoogleServiceAccountId=$GOOGLE_ID" "AlertEmail=$EMAIL" "$@"
}

deploy --no-execute-changeset
read -r -p "Create or update these resources? [y/N] " answer
[ "$answer" = "y" ] || { echo "Nothing was changed."; exit 1; }
deploy

aws cloudformation describe-stacks --stack-name "$STACK" --region "$REGION" \
  --query "Stacks[0].Outputs[].[OutputKey,OutputValue]" --output table
echo "AWS has sent $EMAIL a message to confirm. No alert arrives until you do."
