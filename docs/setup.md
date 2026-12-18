# Setup

Everything here needs your accounts, so it's yours to do. The code is ready.
Steps 1–4 get the collector running; that's the urgent part. The rest can follow over a few days.

## 1. OC Transpo API key (most urgent)

1. Sign up on OC Transpo's developer portal (linked from octranspo.com → Developers → Developer documentation).
2. Subscribe to the GTFS feeds. Note:
   - the URLs for vehicle positions, trip updates and the static GTFS zip,
   - the header name the portal uses for the key. The code assumes `Ocp-Apim-Subscription-Key`
     (Azure API Management's default). If it's different, change `API_KEY_HEADER` in `src/transit/config.py`.
   - any rate limits. Two feeds every minute is about 86,000 calls a month. If that's over the
     limit, change `rate(1 minute)` in `infra/aws/schedule.tf`.
3. Check whether the static GTFS gives the O-Train fixed times or "every N minutes" frequencies
   (`frequencies.txt`). On 2026-12-17 it had none. The O-Train marts pick out rail by
   `route_type = 0` in `routes.txt`, so no route ids need listing.

## 2. AWS account

1. Create the account, choose the **Paid** plan (the Free plan closes when its term ends, which
   would stop collection), and turn on MFA for the root user.
2. Create an admin IAM user or SSO login for yourself and configure the AWS CLI with it.
3. Create a bucket for Terraform state (any name), then:

```bash
cd infra/aws
cp terraform.tfvars.example terraform.tfvars   # fill it in
terraform init -backend-config="bucket=<state bucket>" -backend-config="key=transit/aws.tfstate" -backend-config="region=us-east-2"
```

## 3. First deploy (the Lambdas need an image before they can be created)

```bash
terraform apply -target=aws_ecr_repository.lambda
```

```bash
aws ecr get-login-password --region us-east-2 | docker login --username AWS --password-stdin <ecr_repository_url host>
docker build --platform linux/amd64 --provenance=false -t <ecr_repository_url>:latest ../..
docker push <ecr_repository_url>:latest
```

```bash
terraform apply
```

Then click the confirmation link AWS emails you, or alarms won't reach you.

## 4. Put the API key in SSM

```bash
aws ssm put-parameter --name /transit/octranspo_api_key --type SecureString --overwrite --value '<your key>'
```

Within two minutes, objects should appear under `s3://<raw_bucket>/raw/feed=vehicle_positions/`.
The `transit-vehicle-polls-low` alarm clears once polls succeed.

## 5. Google Cloud

1. Create a project with billing enabled. Do **not** use the BigQuery sandbox: it deletes tables after 60 days.
2. Create a GCS bucket for Terraform state, then:

```bash
cd infra/gcp
cp terraform.tfvars.example terraform.tfvars   # fill it in
terraform init -backend-config="bucket=<state bucket>" -backend-config="prefix=transit/gcp"
terraform apply
```

## 6. GitHub

1. Create the repo and push `main`.
2. Repository variables (Settings → Secrets and variables → Actions → Variables):
   `AWS_ROLE_ARN`, `ECR_REPOSITORY_URL`, `RAW_BUCKET` (Terraform outputs), `BQ_PROJECT`,
   `GCP_WORKLOAD_IDENTITY_PROVIDER`, `GCP_SERVICE_ACCOUNT` (Terraform outputs),
   `CLOUDFLARE_ACCOUNT_ID`, and finally `PIPELINE_ENABLED = true`.
3. Repository secret: `CLOUDFLARE_API_TOKEN` (the "Edit Cloudflare Workers" template, scoped to your account).

## 7. Cloudflare and the domain

1. Nothing to create: the daily workflow runs `wrangler deploy`, which creates the `noseetranspo` Worker (static files, see `wrangler.jsonc`) on first publish.
2. Turn on Web Analytics for it (free, no cookies). That's the visitor count.
3. Buy the `.ca` domain (no "OC Transpo" in the name) and add it as a custom domain.

## 8. First day

The day after collection starts, run the **Daily pipeline** workflow by hand (Actions → Daily
pipeline → Run workflow) and check that `dbt build` passes. The models have run against BigQuery:
the manual run on 2026-12-17 passed, after two SQL fixes. No full day had been collected by then, so
the tables the site reads were built empty. Check the numbers on the first run with a full day.

Every workflow can also be started by hand from the Actions tab (Run workflow).
