"""Uploads <out>/raw to s3://<bucket>/raw, creating a locked-down bucket if asked.

Safety rules:
- AWS keys are read from your own machine (aws configure), never from this code.
- New buckets get public access blocked, encryption on and project tags.
- Raw files are never overwritten: an upload is skipped if the file already exists.
- Every call checks the bucket belongs to your AWS account.
- Works with any S3-compatible store (MinIO, Cloudflare R2, ...) via --endpoint-url.
"""

from __future__ import annotations

import json
import mimetypes
import sys
from dataclasses import dataclass
from pathlib import Path

CONTENT_TYPES = {
    ".csv": "text/csv; charset=utf-8",
    ".json": "application/json",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
# S3 Standard list prices, rounded up (USD): storage per GB-month, and per 1,000 uploads
PRICE_GB_MONTH, PRICE_PER_1000_PUTS = 0.025, 0.005


@dataclass
class Target:
    bucket: str
    region: str
    account: str | None  # None for non-AWS stores
    identity: str


def _clients(region: str | None, aws_profile: str | None, endpoint_url: str | None):
    try:
        import boto3
        from botocore.config import Config
    except ImportError:  # pragma: no cover
        raise SystemExit("boto3 is missing. Run this tool with `uv run`, which installs it for you.") from None
    try:
        session = boto3.Session(profile_name=aws_profile, region_name=region)
    except Exception as exc:  # botocore ProfileNotFound
        raise SystemExit(f"Could not load AWS profile {aws_profile!r}: {exc}") from None
    region = session.region_name or ("us-east-1" if endpoint_url else None)
    if not region:
        raise SystemExit("No AWS region set. Run `aws configure` and enter a region such as ap-south-1, "
                         "or pass --region.")
    options = {"retries": {"max_attempts": 5, "mode": "standard"}}
    if endpoint_url:
        # newer boto3 adds checksums some S3-compatible stores reject; only send them when required
        options.update(request_checksum_calculation="when_required", response_checksum_validation="when_required")
    s3 = session.client("s3", region_name=region, endpoint_url=endpoint_url, config=Config(**options))
    sts = None if endpoint_url else session.client("sts", region_name=region)
    return s3, sts, region


def _friendly(exc: Exception) -> str:
    name = type(exc).__name__
    if name in ("NoCredentialsError", "PartialCredentialsError"):
        return "No AWS credentials found on this machine. Run `aws configure` first."
    if name == "EndpointConnectionError":
        return f"Could not reach AWS: {exc}. Check your internet connection."
    if hasattr(exc, "response"):
        err = exc.response.get("Error", {})
        code = err.get("Code", "")
        if code in ("InvalidClientTokenId", "SignatureDoesNotMatch"):
            return "AWS rejected your access key. If you replaced the key, run `aws configure` again with the new one."
        if code in ("AccessDenied", "403", "Forbidden"):
            return ("Access denied. Either your IAM user lacks S3 permission for this bucket, or the bucket "
                    "belongs to another AWS account.")
        return f"AWS error {code}: {err.get('Message', exc)}"
    return str(exc)


def resolve_target(bucket: str | None, region: str | None, aws_profile: str | None,
                   endpoint_url: str | None):
    s3, sts, region = _clients(region, aws_profile, endpoint_url)
    account, identity = None, endpoint_url or "?"
    if sts:
        try:
            me = sts.get_caller_identity()
        except Exception as exc:
            raise SystemExit(_friendly(exc)) from None
        account, identity = me["Account"], me["Arn"]
        if identity.endswith(":root"):
            print("WARNING: you are using the AWS root user's keys. Use the IAM user's keys instead.")
    if not bucket:
        if not account:
            raise SystemExit("--bucket is required when using --endpoint-url")
        bucket = f"amenome-dev-{account}-{region}"
    return s3, Target(bucket, region, account, identity)


def _owner(target: Target) -> dict:
    return {"ExpectedBucketOwner": target.account} if target.account else {}


def ensure_bucket(s3, target: Target, create: bool) -> bool:
    """Returns True if the bucket was created now."""
    from botocore.exceptions import ClientError

    try:
        s3.head_bucket(Bucket=target.bucket, **_owner(target))
        return False
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code not in ("404", "NoSuchBucket", "NotFound"):
            if code in ("403", "AccessDenied", "Forbidden"):
                raise SystemExit(f"Bucket {target.bucket} exists but you can't use it. It may belong to another "
                                 "AWS account. Pick another name with --bucket.") from None
            raise SystemExit(_friendly(exc)) from None
    if not create:
        raise SystemExit(f"Bucket {target.bucket} does not exist yet. Run again with --create-bucket.")

    params = {"Bucket": target.bucket}
    if target.region != "us-east-1":
        params["CreateBucketConfiguration"] = {"LocationConstraint": target.region}
    try:
        s3.create_bucket(**params)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code == "BucketAlreadyExists":
            raise SystemExit(f"The name {target.bucket} is taken by someone else. "
                             "Pick another with --bucket.") from None
        if code != "BucketAlreadyOwnedByYou":
            raise SystemExit(_friendly(exc)) from None
    owner = _owner(target)
    s3.put_public_access_block(Bucket=target.bucket, PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True,
        "RestrictPublicBuckets": True}, **owner)
    s3.put_bucket_encryption(Bucket=target.bucket, ServerSideEncryptionConfiguration={
        "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]}, **owner)
    s3.put_bucket_tagging(Bucket=target.bucket, Tagging={"TagSet": [
        {"Key": "project", "Value": "amenome"}, {"Key": "env", "Value": "dev"},
        {"Key": "purpose", "Value": "landing-zone"}]}, **owner)
    return True


def _exists(s3, target: Target, key: str) -> bool:
    from botocore.exceptions import ClientError

    try:
        s3.head_object(Bucket=target.bucket, Key=key, **_owner(target))
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def put_new(s3, target: Target, key: str, body: bytes, metadata: dict) -> bool:
    """Upload only if the key is new. Returns False if it was already there."""
    from botocore.exceptions import ClientError

    ctype = CONTENT_TYPES.get(Path(key).suffix) or mimetypes.guess_type(key)[0] or "application/octet-stream"
    params = {"Bucket": target.bucket, "Key": key, "Body": body, "ContentType": ctype, "Metadata": metadata,
              **_owner(target)}
    if target.account:
        params["IfNoneMatch"] = "*"  # S3 refuses atomically if the file exists, so raw data is never replaced
    elif _exists(s3, target, key):
        return False
    try:
        s3.put_object(**params)
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("PreconditionFailed", "412", "ConditionalRequestConflict"):
            return False
        raise


def upload(out_dir: Path, bucket: str | None, region: str | None, aws_profile: str | None,
           endpoint_url: str | None, create_bucket: bool, assume_yes: bool) -> dict:
    raw = out_dir / "raw"
    manifests = sorted((raw / "_manifests").glob("*.json")) if raw.exists() else []
    if not manifests:
        raise SystemExit(f"No generated data in {out_dir}. Run the generate command first.")
    manifest = json.loads(manifests[-1].read_text(encoding="utf-8"))
    files = sorted(p for p in raw.rglob("*") if p.is_file() and "_manifests" not in p.parts)
    meta_by_key = {f["key"]: f for f in manifest["files"]}
    total = sum(p.stat().st_size for p in files) + manifests[-1].stat().st_size

    s3, target = resolve_target(bucket, region, aws_profile, endpoint_url)
    puts = len(files) + 1
    cost = puts / 1000 * PRICE_PER_1000_PUTS
    print(f"AWS identity : {target.identity}")
    print(f"Destination  : s3://{target.bucket}/raw/   (region {target.region})")
    print(f"Files        : {puts} ({total / 1e6:.1f} MB), run {manifest['run_tag']}")
    print(f"Approx. cost : ${cost:.4f} for the uploads, plus ${total / 1e9 * PRICE_GB_MONTH:.5f} per month storage")
    if not assume_yes:
        if not sys.stdin.isatty():
            raise SystemExit("Add --yes to upload without the confirmation prompt.")
        if input("Upload? [y/N] ").strip().lower() not in ("y", "yes"):
            raise SystemExit("Cancelled. Nothing was uploaded.")

    try:
        created = ensure_bucket(s3, target, create_bucket)
        if created:
            print(f"Created bucket {target.bucket}: public access blocked, encryption on, tagged project=amenome")
        uploaded = skipped = 0
        for i, path in enumerate(files, start=1):
            key = "raw/" + path.relative_to(raw).as_posix()
            info = meta_by_key.get(key, {})
            metadata = {"run-tag": manifest["run_tag"], "source": info.get("source", ""),
                        "table": info.get("table", ""), "rows": str(info.get("rows", ""))}
            if put_new(s3, target, key, path.read_bytes(), metadata):
                uploaded += 1
                state = "uploaded"
            else:
                skipped += 1
                state = "already there, skipped"
            print(f"  [{i:>3}/{len(files)}] {key} ({path.stat().st_size / 1024:.0f} KB) {state}")
        # the manifest goes last: when it is present, downstream jobs know the whole run has landed
        mkey = "raw/_manifests/" + manifests[-1].name
        put_new(s3, target, mkey, manifests[-1].read_bytes(), {"run-tag": manifest["run_tag"]})
    except SystemExit:
        raise
    except Exception as exc:
        raise SystemExit(_friendly(exc)) from None

    print(f"\nDone: {uploaded} uploaded, {skipped} skipped (already in the bucket).")
    if target.account:
        print(f"See it in the console: https://s3.console.aws.amazon.com/s3/buckets/{target.bucket}"
              f"?region={target.region}&prefix=raw/")
    return {"bucket": target.bucket, "uploaded": uploaded, "skipped": skipped, "created_bucket": created}


def least_privilege_policy(bucket: str) -> dict:
    """What the IAM user needs after the bucket exists: see it, read files, add files. No deletes."""
    return {
        "Version": "2012-10-17",
        "Statement": [
            {"Sid": "SeeTheLandingBucket", "Effect": "Allow",
             "Action": ["s3:ListBucket", "s3:GetBucketLocation"], "Resource": f"arn:aws:s3:::{bucket}"},
            {"Sid": "ReadAndAddFiles", "Effect": "Allow",
             "Action": ["s3:GetObject", "s3:PutObject"], "Resource": f"arn:aws:s3:::{bucket}/*"},
        ],
    }
