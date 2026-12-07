"""Command line: python -m seed_data {generate,upload,policy} ..."""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

from .generate import Config, run
from .markets import MARKETS


def _date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError("use YYYY-MM-DD") from None


def _aws_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--bucket", help="bucket name (default: amenome-dev-<account id>-<region>)")
    p.add_argument("--region", help="AWS region (default: the one from `aws configure`)")
    p.add_argument("--aws-profile", help="named profile from `aws configure --profile`")
    p.add_argument("--endpoint-url", help="S3-compatible store instead of AWS, e.g. http://localhost:9000 for MinIO")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m seed_data",
                                     description="Fake, messy real-estate data for the Ame No Me landing zone.")
    sub = parser.add_subparsers(dest="command", required=True)

    g = sub.add_parser("generate", help="write the fake source files to a local folder")
    g.add_argument("--out", type=Path, default=Path("output"), help="output folder (default: ./output)")
    g.add_argument("--seed", type=int, default=42, help="same seed = same data (default: 42)")
    g.add_argument("--scale", type=float, default=1.0, help="1.0 = 24 buildings, 2.0 = 48, ... (default: 1.0)")
    g.add_argument("--market", choices=sorted(MARKETS), default="in", help="in = India (default), us = USA")
    g.add_argument("--mess", type=int, choices=[0, 1, 2], default=1,
                   help="0 = no random errors, 1 = realistic (default), 2 = heavy")
    g.add_argument("--as-of", type=_date, default=None, help="pretend today is this date (default: today)")

    u = sub.add_parser("upload", help="upload the generated files to S3")
    u.add_argument("--out", type=Path, default=Path("output"), help="folder made by generate (default: ./output)")
    u.add_argument("--create-bucket", action="store_true", help="create the bucket if it doesn't exist")
    u.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    _aws_args(u)

    pol = sub.add_parser("policy", help="print an IAM policy that limits a user to the bucket")
    _aws_args(pol)

    args = parser.parse_args(argv)
    if args.command == "generate":
        cfg = Config(seed=args.seed, scale=args.scale, market=args.market, mess=args.mess,
                     as_of=args.as_of or date.today())
        summary = run(cfg, args.out)
        print(f"Generated {summary['files']} files ({summary['bytes'] / 1e6:.1f} MB) in {args.out / 'raw'}")
        print(f"Landlord: {summary['landlord']}, history from {summary['history_from']}, as of {cfg.as_of}")
        for table, rows in summary["rows_per_table"].items():
            print(f"  {table:40s} {rows:>7,} rows")
        issues = sum(summary["injected_row_issues"].values())
        print(f"Injected {issues} row-level problems and {sum(summary['injected_cell_issues'].values()):,} "
              f"cell-level ones (answer key in {args.out / '_truth'})")
        print("Next: python -m seed_data upload --create-bucket")
    elif args.command == "upload":
        from .upload import upload
        upload(args.out, args.bucket, args.region, args.aws_profile, args.endpoint_url, args.create_bucket, args.yes)
    else:
        from .upload import least_privilege_policy, resolve_target
        bucket = args.bucket
        if not bucket:
            _, target = resolve_target(None, args.region, args.aws_profile, args.endpoint_url)
            bucket = target.bucket
        print(json.dumps(least_privilege_policy(bucket), indent=2))


if __name__ == "__main__":
    main()
