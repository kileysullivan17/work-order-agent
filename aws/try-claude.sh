#!/usr/bin/env bash
# Asks Claude Haiku to say hello in each way this AWS account might allow, and prints what
# answered. It creates nothing. Run it in AWS CloudShell:
#
#   bash aws/try-claude.sh
set -uo pipefail
REGION="${AWS_REGION:-us-east-2}"
echo "Region: $REGION"

runtime() {
  local out
  if out="$(aws bedrock-runtime converse --region "$REGION" --model-id "$1" \
    --messages '[{"role":"user","content":[{"text":"Say hello."}]}]' \
    --inference-config '{"maxTokens":50}' \
    --query 'output.message.content[0].text' --output text 2>&1)"; then
    echo "WORKS    runtime  $1"
  else
    echo "REFUSED  runtime  $1"
    echo "         $(echo "$out" | tr '\n' ' ' | cut -c1-300)"
  fi
}

# The newer endpoint keeps the call in one region. curl signs it with CloudShell's own
# short-lived keys, which are never printed.
mantle() {
  local out code
  out="$(
    eval "$(aws configure export-credentials --format env)"
    curl -sS -w '\n%{http_code}' "https://bedrock-mantle.$REGION.api.aws/anthropic/v1/messages" \
      --aws-sigv4 "aws:amz:$REGION:bedrock-mantle" --user "$AWS_ACCESS_KEY_ID:$AWS_SECRET_ACCESS_KEY" \
      -H "x-amz-security-token: ${AWS_SESSION_TOKEN:-}" -H "anthropic-version: 2023-06-01" \
      -H "content-type: application/json" \
      -d "{\"model\":\"$1\",\"max_tokens\":50,\"messages\":[{\"role\":\"user\",\"content\":\"Say hello.\"}]}" 2>&1
  )"
  code="$(echo "$out" | tail -1)"
  if [ "$code" = 200 ]; then
    echo "WORKS    mantle   $1"
  else
    echo "REFUSED  mantle   $1"
    echo "         $(echo "$out" | tr '\n' ' ' | cut -c1-300)"
  fi
}

runtime us.anthropic.claude-haiku-5-5
runtime us.anthropic.claude-haiku-4-5-20251001-v1:0
mantle anthropic.claude-haiku-4-5
