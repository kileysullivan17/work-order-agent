# AWS: Claude on Bedrock, and the uptime check

Everything on AWS is in [`aws/template.yaml`](../aws/template.yaml), a CloudFormation template: a role, a Lambda function with its schedule and alarm, and a budget. [Decision record 8](adr/0008-claude-on-bedrock-behind-a-setting.md) says why.

## What happens when a run calls Bedrock

1. The service asks Google's metadata server for an identity token: a signed JWT that says which service account is asking, and who it is for (`aud`).
2. It sends that token to AWS STS with `AssumeRoleWithWebIdentity`. That call is not signed, because there is no key to sign it with.
3. AWS checks Google's signature and the role's conditions: this service account, this audience.
4. AWS returns an access key, a secret and a session token that last one hour. botocore keeps them in memory and repeats steps 1 to 3 before they run out.
5. The call to Claude is an HTTPS `POST` to `/model/{model ID}/converse`, signed with those keys (SigV4). The request names the `Grouping` tool and requires it, so the answer comes back as JSON in that shape.
6. The code checks the answer exactly as it does for Anthropic's API.

## Set it up

You need an AWS account.

1. In the Bedrock console, open a Claude model in the model catalog and submit the use case form. Each account does this once. Then send Claude Haiku a message in the playground, which also starts the model's subscription.
2. Find the numeric ID of the service's Google service account, in Google Cloud Shell:

   ```
   gcloud iam service-accounts describe woa-runtime@YOUR_PROJECT_ID.iam.gserviceaccount.com --format='value(uniqueId)'
   ```

3. In AWS CloudShell, run the commands below. New AWS accounts are given one region, which for the United States is Ohio (`us-east-2`), and everything here is set to that. `bash aws/try-claude.sh` shows which Claude models the account may call.

   ```
   git clone https://github.com/kileysullivan17/work-order-agent && cd work-order-agent
   bash aws/deploy.sh GOOGLE_SERVICE_ACCOUNT_ID YOUR_EMAIL
   ```

   It asks before it makes anything. Confirm the message AWS sends to your email, or no alert will arrive.
4. In GitHub, under Settings, Secrets and variables, Actions, Variables, set `AWS_BEDROCK_ROLE_ARN` to the role the script printed and `MODEL_PROVIDER` to `bedrock`. None of these is a secret.
5. Run the CI workflow on `main`. The new revision takes visitors only if it passes the eval gate.

To go back, set `MODEL_PROVIDER` to `anthropic` and run the workflow again.

The model is `us.anthropic.claude-haiku-4-5-20251001-v1:0`, which a new AWS account may call. If yours may also call `us.anthropic.claude-haiku-5-5`, set the variable `BEDROCK_MODEL` to that.

Do not add `accounts.google.com` as an IAM identity provider in the account. AWS has it built in, and an entry of your own takes its place and breaks step 3.

## The uptime check

[`aws/uptime_check/handler.py`](../aws/uptime_check/handler.py) runs every hour:

| Check | Request | Passes when |
| --- | --- | --- |
| health | `GET /health` | 200 and `"ok": true` |
| database | `GET /api/inspection-findings` with a cookie that matches nothing | 401, which the service can only say after a database lookup |
| approval refused | `POST` an approval with no cookie | 401 |

Each is tried three times, so a cold start is not reported as an outage. A failure raises an exception, Lambda counts an error, and the CloudWatch alarm emails through SNS. The checks make no workspace and call no model.

## Cost

Bedrock is billed for each token. On AWS's free plan that comes out of the account's credits; when the plan ends, set `MODEL_PROVIDER` back to `anthropic`. The budget emails at half of $5 in a month, and again if the month is forecast to pass it. It warns and does not stop anything; `DAILY_RUN_CAP` is what limits the runs.

To remove it all: `aws cloudformation delete-stack --stack-name work-order-agent`, then delete the `work-order-agent-deploy-...` bucket.
