# The grouping model can run on Amazon Bedrock, behind a setting

The grouping model is called at Anthropic's API unless `MODEL_PROVIDER` is `bedrock`. Then the same model family is called on Amazon Bedrock with the same prompt, the same answer format and the same checks in code. The service stays on Google Cloud Run. Moving it to AWS would change everything at once and prove less: here the eval gate can say whether the provider made a difference, because nothing else did.

The service holds no AWS access key. It hands AWS the identity token Google gives its service account, and AWS returns keys that last an hour. This is the idea behind decision record 6, used a third time. The role trusts that one service account and can only call Claude Haiku.

## Consequences

- A change of provider goes through the eval gate before visitors see it, like any other revision. The grader stays on Anthropic's API, so both providers are judged by the same model.
- New AWS accounts can be refused the newest Claude models, so the Bedrock model is a setting of its own. A run on an older model is a comparison of models as well as providers, and has to be reported as one.
- If AWS cannot be reached or refuses, the run falls back to one draft for each finding, as it does when Anthropic cannot be reached.
- The service now depends on `boto3` and `langchain-aws`, which makes the image larger. They are loaded only when Bedrock is turned on.
- botocore has no public way to be given credentials that renew themselves, so one private attribute is set in `agent/bedrock.py`. A test covers the renewal and will fail if that changes.

# A Lambda function checks the service from outside

The deploy checks the live service once, and nothing checked it afterwards. A small AWS Lambda function now does, every hour, and an alarm sends an email when it fails. It runs on another cloud on purpose: a check that lives beside the service goes down with it. It is given no secret and can only write its own log.
