#!/usr/bin/env bash
# One-time Google Cloud setup for deploying the inspection-to-work-order agent to
# Cloud Run from GitHub Actions. It follows the setup script in Ask the Spec. Run it
# from the repository root, signed in to gcloud, once billing is linked to the project:
#
#   bash scripts/gcp-setup.sh YOUR_PROJECT_ID
#
# What it creates, all inside that one project:
#   - the APIs a Cloud Run deploy needs, with Cloud Build to build the image
#   - an Artifact Registry repository for the image
#   - a bucket for Cloud Build's source and logs
#   - two service accounts: a deployer (used by GitHub Actions, and by the builds it
#     starts) and a runtime account (what the running service may do: read its secrets)
#   - keyless sign-in for GitHub Actions (Workload Identity Federation), limited to the
#     main branch of kileysullivan17/work-order-agent
#   - five secrets in Secret Manager. Four are copied from .env; the fifth, the eval
#     gate's key, is generated here. No value is printed or written to disk.
#   - three repository variables in GitHub, if the gh CLI is signed in; none of them is
#     a credential
#
# Safe to run again: anything that already exists is left alone, a secret included. To
# change a secret's value, add a version yourself:
#   printf '%s' "$VALUE" | gcloud secrets versions add NAME --data-file=-

set -euo pipefail

PROJECT_ID="${1:?Usage: bash scripts/gcp-setup.sh YOUR_PROJECT_ID}"
REGION="us-west1"
GITHUB_REPO="kileysullivan17/work-order-agent"
AR_REPO="work-order-agent"
DEPLOYER="woa-deployer"
RUNTIME="woa-runtime"
POOL="github"
PROVIDER="work-order-agent"
BUCKET="$PROJECT_ID-build"
FROM_ENV=(ANTHROPIC_API_KEY DATABASE_URL LANGFUSE_PUBLIC_KEY LANGFUSE_SECRET_KEY)
GATE_KEY="EVAL_GATE_KEY"

say() { printf '\n== %s\n' "$*"; }

# A new service account can take a few seconds to be usable in a binding.
retry() {
  local n
  for n in 1 2 3 4 5; do
    "$@" >/dev/null 2>&1 && return 0
    sleep 5
  done
  "$@" >/dev/null
}

# One value from .env, without printing it.
env_value() { grep -E "^(export )?$1=" .env | head -1 | cut -d= -f2- | tr -d "\"'\r" || true; }

[ -f .env ] || { echo "Run this from the repository root: .env is not here." >&2; exit 1; }

gcloud config set project "$PROJECT_ID" >/dev/null
if [ "$(gcloud billing projects describe "$PROJECT_ID" --format='value(billingEnabled)')" != "True" ]; then
  echo "Billing is not linked to $PROJECT_ID yet. Link it in the console, then run this again." >&2
  exit 1
fi
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
DEPLOYER_SA="$DEPLOYER@$PROJECT_ID.iam.gserviceaccount.com"
RUNTIME_SA="$RUNTIME@$PROJECT_ID.iam.gserviceaccount.com"

say "Enabling APIs (takes a minute the first time)"
gcloud services enable run.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com cloudbuild.googleapis.com storage.googleapis.com \
  iam.googleapis.com iamcredentials.googleapis.com sts.googleapis.com

say "Artifact Registry repository"
gcloud artifacts repositories describe "$AR_REPO" --location="$REGION" >/dev/null 2>&1 ||
  gcloud artifacts repositories create "$AR_REPO" --repository-format=docker --location="$REGION" \
    --description="Inspection-to-work-order agent images"

say "Bucket for Cloud Build's source and logs"
gcloud storage buckets describe "gs://$BUCKET" >/dev/null 2>&1 ||
  gcloud storage buckets create "gs://$BUCKET" --location="$REGION" --uniform-bucket-level-access

say "Service accounts"
for sa in "$DEPLOYER" "$RUNTIME"; do
  gcloud iam service-accounts describe "$sa@$PROJECT_ID.iam.gserviceaccount.com" >/dev/null 2>&1 ||
    gcloud iam service-accounts create "$sa" --display-name="Work order agent $sa"
done

say "Deployer permissions"
# Deploy the service, start builds, write build logs, and use the project's APIs.
for role in roles/run.admin roles/cloudbuild.builds.editor roles/logging.logWriter \
  roles/serviceusage.serviceUsageConsumer; do
  retry gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:$DEPLOYER_SA" --role="$role" --condition=None
done
retry gcloud artifacts repositories add-iam-policy-binding "$AR_REPO" --location="$REGION" \
  --member="serviceAccount:$DEPLOYER_SA" --role=roles/artifactregistry.writer
for role in roles/storage.objectAdmin roles/storage.legacyBucketReader; do
  retry gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" \
    --member="serviceAccount:$DEPLOYER_SA" --role="$role"
done
# The deployer may run the service as the runtime account, and its builds as itself.
for sa in "$RUNTIME_SA" "$DEPLOYER_SA"; do
  retry gcloud iam service-accounts add-iam-policy-binding "$sa" \
    --member="serviceAccount:$DEPLOYER_SA" --role=roles/iam.serviceAccountUser
done

say "Keyless sign-in for GitHub Actions"
gcloud iam workload-identity-pools describe "$POOL" --location=global >/dev/null 2>&1 ||
  gcloud iam workload-identity-pools create "$POOL" --location=global --display-name="GitHub Actions"
gcloud iam workload-identity-pools providers describe "$PROVIDER" --location=global \
  --workload-identity-pool="$POOL" >/dev/null 2>&1 ||
  gcloud iam workload-identity-pools providers create-oidc "$PROVIDER" --location=global \
    --workload-identity-pool="$POOL" --display-name="work-order-agent main" \
    --issuer-uri="https://token.actions.githubusercontent.com" \
    --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref" \
    --attribute-condition="assertion.repository=='$GITHUB_REPO' && assertion.ref=='refs/heads/main'"
retry gcloud iam service-accounts add-iam-policy-binding "$DEPLOYER_SA" \
  --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/$POOL/attribute.repository/$GITHUB_REPO"

say "Secrets (values are copied from .env or generated; none is shown)"
for name in "${FROM_ENV[@]}" "$GATE_KEY"; do
  if gcloud secrets describe "$name" >/dev/null 2>&1; then
    echo "  $name: already set, left alone"
  else
    if [ "$name" = "$GATE_KEY" ]; then
      value="$(openssl rand -hex 32)"
    else
      value="$(env_value "$name")"
    fi
    if [ -z "$value" ]; then
      echo "  $name: not in .env, skipped; the service will not deploy until it is set"
      continue
    fi
    gcloud secrets create "$name" --replication-policy=automatic >/dev/null
    printf '%s' "$value" | gcloud secrets versions add "$name" --data-file=- >/dev/null
    unset value
    echo "  $name: saved"
  fi
  retry gcloud secrets add-iam-policy-binding "$name" --member="serviceAccount:$RUNTIME_SA" \
    --role=roles/secretmanager.secretAccessor
done
# The deploy job runs the eval gate, which needs the grader's key and the gate's key.
# Those are the only two secrets the deployer can read.
for name in ANTHROPIC_API_KEY "$GATE_KEY"; do
  retry gcloud secrets add-iam-policy-binding "$name" --member="serviceAccount:$DEPLOYER_SA" \
    --role=roles/secretmanager.secretAccessor
done

WIF="projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/$POOL/providers/$PROVIDER"
say "Repository variables in GitHub (not secrets: none is a credential)"
if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
  gh variable set GCP_PROJECT_ID --repo "$GITHUB_REPO" --body "$PROJECT_ID"
  gh variable set GCP_WIF_PROVIDER --repo "$GITHUB_REPO" --body "$WIF"
  gh variable set GCP_DEPLOY_SA --repo "$GITHUB_REPO" --body "$DEPLOYER_SA"
  echo "  set GCP_PROJECT_ID, GCP_WIF_PROVIDER and GCP_DEPLOY_SA"
else
  cat <<VARS
  gh is not signed in. Add these in GitHub: repo Settings > Secrets and variables >
  Actions > Variables tab

  GCP_PROJECT_ID    $PROJECT_ID
  GCP_WIF_PROVIDER  $WIF
  GCP_DEPLOY_SA     $DEPLOYER_SA

VARS
fi

say "Done. The next push to main deploys."
