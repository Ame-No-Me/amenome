# Seed data for the S3 landing zone

This tool makes realistic, messy fake data for a commercial landlord and uploads it to S3, into the
raw "landing zone" of the Ame No Me architecture. Later steps (cleaning into Iceberg, the ontology,
apps) need data to work on. This is that data.

Everything is fake. Emails use the reserved `.example` domain and US phone numbers use the
fictional 555-01xx range, so a demo can never email or text a real person. Indian phone numbers
are random, so never send messages to them.

## One-time setup (Windows PowerShell)

1. Install uv, which installs Python and the libraries for you:
   `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
   Then open a new PowerShell window.
2. Make sure `aws configure` has your IAM user's access key and a region (we use `ap-south-1`).
   `aws sts get-caller-identity` should print your IAM user, not `root`.

## Run it

From this folder:

```powershell
uv run python -m seed_data generate                   # writes files to .\output (no AWS needed)
uv run python -m seed_data upload --create-bucket     # first time: creates the bucket, then uploads
```

`generate` takes about a second. Open the files in `output\raw` to see the mess before uploading.
`upload` shows who you are logged in as, where the files will go and the cost, then asks before
uploading. Running `upload` again is safe: files that are already in the bucket are skipped, never
replaced.

The default bucket name is `amenome-dev-<your account id>-<region>`, so it's unique and you don't
have to choose one. Use `--bucket` to pick your own.

## What you get

One fake landlord (Saptaparni Commercial Estates: 24 buildings, about 550 units, 450 active leases),
with 2 years of history, exported by 4 pretend systems that don't agree with each other:

| Source | What it is | Format | Main problems to clean |
|---|---|---|---|
| `pms` | Property management system: properties, units, tenants, leases | CSV | mixed date formats, rents like `₹1,25,000`, duplicate tenants, broken IDs, conflicting statuses |
| `accounting` | Receivables ledger (monthly) and customer list | CSV | own customer codes and contract refs; the landlord changed accounting software partway through, so older files have a title line, Debit/Credit columns and a totals line |
| `maintenance` | Work-order app's API dumps (monthly) | JSON | the API changed partway through (timestamps, field names, nesting); the same ticket appears in several dumps |
| `spreadsheets` | Asset managers' renewal tracker | Excel | title block, informal tenant names, several units in one row, dates typed as text, `4.5L` rents, colour coding |

There are also hidden patterns for the AI and rules to find: about 5% of tenants stop paying rent,
and their maintenance tickets pile up and get fixed slowly in the months before.

## Layout in S3

```
s3://<bucket>/raw/<source>/<table>/ingest_date=YYYY-MM-DD/<file>__<run tag>.<ext>
s3://<bucket>/raw/_manifests/seed_run__<run tag>.json
```

The manifest lists every file with its row count and checksum, plus the months when the accounting
software and the maintenance API changed. It's uploaded last, so when it's there, the whole run has
landed. Nothing in `raw/` is ever changed after upload.

## Lock down your IAM user (do this after the first upload)

Your IAM user has "S3 Full Access", which can delete every bucket in the account. Once the bucket
exists, it only needs to read and add files there:

1. Run `uv run python -m seed_data policy`. It prints a policy with your bucket name in it.
2. In the AWS console, go to IAM, then Users, then your user, then Permissions, then Add permissions,
   then Create inline policy. Open the JSON tab, paste the policy and save it as `amenome-landing-zone`.
3. On the same page, remove `AmazonS3FullAccess`.
4. Run `upload` again. Everything should say "skipped", which proves read and write still work.

After this the user can't create buckets or delete files. That's intended. Do those in the console.

## Options

| Option | Default | Meaning |
|---|---|---|
| `--seed` | 42 | Same seed, same data. Change it for a different landlord. |
| `--scale` | 1.0 | 2.0 means 48 buildings and roughly double the rows. |
| `--market` | `in` | `in` = India (₹, GST, Indian cities); `us` = USA ($, no tax on rent). |
| `--mess` | 1 | 0 = no random errors, 1 = realistic, 2 = heavy. |
| `--as-of` | today | Pretend today is this date (YYYY-MM-DD). |
| `--endpoint-url` | none | Upload to an S3-compatible store instead of AWS, e.g. MinIO. Needs `--bucket`. |

## Answer key

`output\_truth` holds the clean truth and is not uploaded: which records are the same tenant across
systems, every injected error, and each tenant's balance and 30-day overdue amount. Use it to test
the cleaning pipeline later.

## Cost

About 64 files and 6 MB: well under $0.01 for the uploads, and a fraction of a cent per month for
storage at S3 Standard prices.

## Tests

```powershell
uv run --group test pytest
```

They use a fake S3 (moto), so they never touch AWS.

## Not covered yet

- Scanned lease PDFs (the architecture plans OCR plus LLM extraction for these).
- Daily incremental drops. Today every run lands as one batch on one `ingest_date`.
