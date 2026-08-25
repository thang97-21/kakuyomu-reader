# AWS Lambda deployment and live-test handoff

This replaces the retired Azure Functions, Table/Blob Storage, Static Web Apps,
and Azure auth path. The service now uses Lambda behind API Gateway HTTP API,
DynamoDB for the registry/progress/config rows, private S3 for raw and
translated Markdown, Cognito for reader identity, and CloudFront for the SPA
and `/api/*` proxy. AWS is serverless transport, identity, and storage only:
every model request is sent by `DeepSeekTranslator` to DeepSeek's
Anthropic-compatible `https://api.deepseek.com/anthropic` endpoint. This
stack neither configures nor permits an Amazon Bedrock model invocation.

## One-time prerequisites

1. Install AWS CLI and AWS SAM CLI, authenticate an AWS account, and create a
   private deployment-artifact S3 bucket. This artifact bucket is separate from
   the stack-managed reader-content bucket.
2. Create a GitHub OIDC IAM role trusted only by this repository/branch. Give
   it CloudFormation, SAM deployment, S3 artifact/site upload, CloudFront
   invalidation, and IAM pass-role permissions limited to this stack. Use OIDC,
   not long-lived AWS access keys.
3. Set GitHub **Actions variables**: `AWS_REGION`, `AWS_ROLE_TO_ASSUME`,
   `AWS_STACK_NAME`, `AWS_SAM_ARTIFACT_BUCKET`, and a globally unique lower-case
   `COGNITO_DOMAIN_PREFIX`.
4. Store `DEEPSEEK_API_KEY` and `INGEST_BEARER_TOKEN` as Lambda environment
   variables after stack creation. Generate the latter with `secrets.token_hex(32)`.
   The former is used exclusively by the DeepSeek Anthropic endpoint; never put
   either secret in `template.yaml`, `config.js`, GitHub variables, or logs.
   `TranslationWorkerFunction` must receive the same `DEEPSEEK_API_KEY` after
   deployment; it performs the long-running queued episode call and cannot
   inherit the reader function's environment.
   `SweepFunction` (the optional background-translation sweep, off by default —
   see `auto_translate` in `config.yaml`) needs `DEEPSEEK_API_KEY` too, the same
   way and for the same reason as the other two Lambdas; it does not need
   `INGEST_BEARER_TOKEN`, since EventBridge Scheduler invokes it directly, never
   through an authenticated route. `template.yaml`'s `Globals` block only
   reaches the variables it lists — a fresh function is a fresh manual step.
   `IngestSyncFunction` (the optional Kakuyomu sync, off by default — see
   `ingest_sync` in `config.yaml`) needs `DEEPSEEK_API_KEY` for the same reason:
   it calls the same metadata-translation path as the interactive ingestion
   route whenever a series' scraped title/author/synopsis actually changed.
   It does not need `INGEST_BEARER_TOKEN` either, for the same reason as
   `SweepFunction` — Scheduler invokes it directly, and it talks to `Storage`
   in-process rather than calling this app's own HTTP routes.

## First deployment

```powershell
sam build
sam deploy --guided
```

When prompted, use `template.yaml`, choose a stack name and region, provide
`CognitoDomainPrefix`, and provide your existing artifact bucket. Then set the
two runtime secrets:

```powershell
aws lambda update-function-configuration --function-name <reader-function-name> --environment "Variables={READER_DYNAMODB_TABLE=<table>,READER_S3_BUCKET=<bucket>,REQUIRE_INTERACTIVE_AUTH=true,DEEPSEEK_API_KEY=<secret>,INGEST_BEARER_TOKEN=<secret>}"
```

The template creates two Lambdas from the same FastAPI/Mangum handler. API
Gateway sends only the three ingestion POST routes to the unauthenticated
Lambda; those routes still require the application bearer token. Every other
`/api/*` route uses the Cognito JWT authorizer and the app additionally requires
the verified `sub` claim from the API Gateway event.

## Create the one reader account

In Cognito, create a single user in the stack's user pool and set a permanent
password. The SPA performs Cognito Hosted UI authorization-code flow with PKCE;
the GitHub workflow generates its public `frontend/config.js` after deployment.
No custom login backend exists to misplace a password, because there is no need
to invent one.

## Live test order

1. Open the `SiteUrl` CloudFormation output and sign in through Cognito.
2. Confirm an unauthenticated request to an interactive `/api/*` endpoint gets
   an API Gateway 401; confirm an ingestion POST without its bearer token gets
   the backend 401.
3. Add a work with `POST /api/series` — `ingest_sync.enabled` ships `true` in
   `config.yaml`, so nothing else needs flipping before this works. Either
   run `IngestSyncFunction` once by hand (`aws lambda invoke`) or wait for
   its 4-hour schedule; `PATCH /api/config` can still set
   `ingest_sync.enabled: false` from Settings if you want to pause it later.
   Episode discovery is automatic — `backend/kakuyomu_scraper.py`'s
   `discover_series` parses the landing page's embedded data for the
   complete episode list, no manual URL entry, no fallback path. The
   Tampermonkey userscript this replaced is retired — `userscript/` no
   longer exists in this repo. If discovery ever fails for a series
   (Kakuyomu changed the underlying page structure; see `discover_series`'s
   docstring for what that data actually is and why it's undocumented), that
   series is skipped and logged until the parser is updated to match —
   there is no manual-entry escape hatch by design.
4. Open an untranslated episode, then reopen it on another signed-in device;
   the second read must render from S3 cache without a second DeepSeek call.
5. Confirm progress and export; S3 contains the raw/translated Markdown while
   DynamoDB contains only registry, ordering, and progress metadata. Provider-
   returned thinking, when available, is debug-only in `/tmp/THINKING`; it is
   not copied into either service and vanishes when Lambda recycles.

## Local smoke test

Use the memory storage mode for app-only tests, or run `sam local start-api`
after `sam build` for API Gateway/Lambda proxy behavior. `sam local` does not
replace a Cognito JWT verification test; that is a deployed API Gateway check.

## Why this shape is compatible

AWS SAM's `AWS::Serverless::HttpApi` creates API Gateway HTTP API routes, and
SAM can apply JWT authorizers to those routes. Mangum adapts the existing ASGI
FastAPI app to Lambda events; its route layer does not know DynamoDB, S3, or
AWS SDK details. AWS’s documented DynamoDB `get_item`/`put_item`/`query` model
maps directly to the existing `Storage` contract, while S3 stores each complete
Markdown object atomically. [SAM HTTP API](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/sam-resource-httpapi.html), [SAM GitHub deployment](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/deploying-using-github.html), [DynamoDB Boto3 guide](https://docs.aws.amazon.com/boto3/latest/guide/dynamodb.html), [S3 put_object](https://docs.aws.amazon.com/boto3/latest/reference/services/s3/bucket/put_object.html).
