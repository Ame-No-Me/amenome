from datetime import date

import pytest

moto = pytest.importorskip("moto")
boto3 = pytest.importorskip("boto3")

from seed_data.generate import Config, run  # noqa: E402
from seed_data.upload import least_privilege_policy, upload  # noqa: E402

REGION = "ap-south-1"


@pytest.fixture
def aws(monkeypatch):
    for k, v in {"AWS_ACCESS_KEY_ID": "testing", "AWS_SECRET_ACCESS_KEY": "testing",
                 "AWS_DEFAULT_REGION": REGION}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with moto.mock_aws():
        yield boto3.client("s3", region_name=REGION)


@pytest.fixture
def generated(tmp_path):
    out = tmp_path / "out"
    run(Config(seed=3, scale=0.2, as_of=date(2026, 11, 11)), out)
    return out


def test_first_upload_creates_a_locked_down_bucket(aws, generated):
    result = upload(generated, None, REGION, None, None, create_bucket=True, assume_yes=True)
    bucket = result["bucket"]
    assert bucket == f"amenome-dev-123456789012-{REGION}"  # moto's fake account id
    assert result["created_bucket"] and result["uploaded"] > 0 and result["skipped"] == 0
    pab = aws.get_public_access_block(Bucket=bucket)["PublicAccessBlockConfiguration"]
    assert all(pab.values())
    rule = aws.get_bucket_encryption(Bucket=bucket)["ServerSideEncryptionConfiguration"]["Rules"][0]
    assert rule["ApplyServerSideEncryptionByDefault"]["SSEAlgorithm"] == "AES256"
    tags = {t["Key"]: t["Value"] for t in aws.get_bucket_tagging(Bucket=bucket)["TagSet"]}
    assert tags["project"] == "amenome"
    keys = [o["Key"] for o in aws.list_objects_v2(Bucket=bucket)["Contents"]]
    assert any(k.startswith("raw/_manifests/") for k in keys)
    assert all(k.startswith("raw/") for k in keys)


def test_upload_never_overwrites_raw_files(aws, generated):
    upload(generated, None, REGION, None, None, create_bucket=True, assume_yes=True)
    again = upload(generated, None, REGION, None, None, create_bucket=False, assume_yes=True)
    assert again["uploaded"] == 0 and again["skipped"] > 0


def test_missing_bucket_needs_explicit_create(aws, generated):
    with pytest.raises(SystemExit, match="--create-bucket"):
        upload(generated, None, REGION, None, None, create_bucket=False, assume_yes=True)


def test_upload_without_generated_data_explains_what_to_do(aws, tmp_path):
    with pytest.raises(SystemExit, match="generate"):
        upload(tmp_path / "nothing", None, REGION, None, None, create_bucket=True, assume_yes=True)


def test_policy_allows_reading_and_adding_but_not_deleting():
    policy = least_privilege_policy("my-bucket")
    actions = {a for s in policy["Statement"] for a in s["Action"]}
    assert actions == {"s3:ListBucket", "s3:GetBucketLocation", "s3:GetObject", "s3:PutObject"}
    assert not any("Delete" in a for a in actions)
