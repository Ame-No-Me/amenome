import csv
import json
from collections import defaultdict
from datetime import date
from pathlib import Path

import pytest
from openpyxl import load_workbook

from seed_data.generate import Config, run
from seed_data.output import MARKER

AS_OF = date(2026, 11, 11)


def _gen(tmp_path: Path, name: str = "out", **kw) -> tuple[Path, dict]:
    cfg = Config(**{"seed": 7, "scale": 0.5, "market": "in", "mess": 1, "as_of": AS_OF, **kw})
    out = tmp_path / name
    return out, run(cfg, out)


def _read(out: Path, source: str, table: str) -> list[dict]:
    rows = []
    for f in sorted((out / "raw" / source / table).rglob("*.csv")):
        with open(f, newline="", encoding="utf-8-sig") as fh:
            rows += list(csv.DictReader(fh))
    return rows


def _manifest(out: Path) -> dict:
    return json.loads(next((out / "raw" / "_manifests").glob("*.json")).read_text(encoding="utf-8"))


def test_same_settings_give_identical_files(tmp_path):
    a, _ = _gen(tmp_path, "a")
    b, _ = _gen(tmp_path, "b")
    hashes = lambda out: {f["key"]: f["sha256"] for f in _manifest(out)["files"]}  # noqa: E731
    assert hashes(a) == hashes(b)


def test_different_settings_get_a_different_run_tag(tmp_path):
    assert Config(seed=1, as_of=AS_OF).run_tag != Config(seed=1, mess=2, as_of=AS_OF).run_tag


def test_layout_matches_the_landing_zone_convention(tmp_path):
    out, summary = _gen(tmp_path)
    keys = [f["key"] for f in _manifest(out)["files"]]
    assert all(k.startswith("raw/") and f"/ingest_date={AS_OF}/" in k for k in keys)
    assert {k.split("/")[1] for k in keys} == {"pms", "accounting", "maintenance", "spreadsheets"}
    assert summary["files"] == len(keys)


def test_clean_mode_has_no_random_errors_and_all_references_resolve(tmp_path):
    out, summary = _gen(tmp_path, mess=0)
    assert set(summary["injected_row_issues"]) <= {"report_layout"}  # old ledger layout is structural
    assert summary["injected_cell_issues"] == {}
    props = {r["property_id"] for r in _read(out, "pms", "properties")}
    units = _read(out, "pms", "units")
    tenants = {r["tenant_id"] for r in _read(out, "pms", "tenants")}
    leases = _read(out, "pms", "leases")
    assert len(props) == summary["world"]["properties"]
    assert all(u["property_id"] in props for u in units)
    unit_ids = {u["unit_id"] for u in units}
    assert all(lz["unit_id"] in unit_ids and lz["tenant_id"] in tenants for lz in leases)
    assert len({lz["lease_id"] for lz in leases}) == len(leases)


def test_messy_mode_injects_logged_problems(tmp_path):
    out, summary = _gen(tmp_path, mess=2)
    issues = summary["injected_row_issues"]
    for kind in ("duplicate_row", "duplicate_entity", "orphan_reference"):
        assert issues.get(kind, 0) > 0, kind
    logged = list(csv.DictReader(open(out / "_truth" / "injected_issues.csv", encoding="utf-8")))
    assert len(logged) == sum(issues.values())
    # every logged orphan unit really points at a property that doesn't exist
    props = {r["property_id"] for r in _read(out, "pms", "properties")}
    orphan_units = {i["record_key"] for i in logged if i["table"] == "units" and i["issue"] == "orphan_reference"}
    for u in _read(out, "pms", "units"):
        if u["unit_id"] in orphan_units:
            assert u["property_id"] not in props


def _amount(text: str) -> float:
    return float(text) if text else 0.0


def test_clean_ledger_reconciles_with_the_answer_key(tmp_path):
    """Parse both accounting layouts and check balances match the hidden truth."""
    out, _ = _gen(tmp_path, mess=0)
    balance = defaultdict(float)
    for f in sorted((out / "raw" / "accounting" / "ledger_entries").rglob("*.csv")):
        with open(f, newline="", encoding="utf-8-sig") as fh:
            lines = list(csv.reader(fh))
        if lines[0][0].startswith("entry_id"):  # new layout
            for r in (dict(zip(lines[0], row)) for row in lines[1:]):
                if r["entry_type"] in ("DEPOSIT", "DEPOSIT_REFUND"):
                    continue
                sign = 1 if r["dr_cr"] == "DR" else -1
                balance[r["customer_code"]] += sign * float(r["amount"])
        else:  # old layout: title line, header, rows, totals line
            header, body = lines[1], lines[2:-1]
            assert lines[-1][7] == "Grand Total"
            for r in (dict(zip(header, row)) for row in body):
                if "security deposit" in r["Narration"].lower() and "adjusted" not in r["Narration"].lower():
                    continue
                balance[r["Party Code"]] += _amount(r["Debit"]) - _amount(r["Credit"])
    truth = {r["customer_code"]: float(r["balance_as_of"])
             for r in csv.DictReader(open(out / "_truth" / "tenants.csv", encoding="utf-8"))}
    for code, value in truth.items():
        assert balance.get(code, 0.0) == pytest.approx(value, abs=0.05), code


def test_maintenance_dumps_change_shape_at_the_api_switch(tmp_path):
    out, summary = _gen(tmp_path)
    switch = summary["maintenance_api_change"][:7]
    files = sorted((out / "raw" / "maintenance" / "work_orders").rglob("*.json"))
    for f in files:
        payload = json.loads(f.read_text(encoding="utf-8"))
        month = f.name.split("_")[2]
        if month < switch:
            assert "results" in payload and all(isinstance(r["created_at"], int) for r in payload["results"])
        else:
            assert "data" in payload and all(isinstance(r["created_at"], str) for r in payload["data"])


def test_tracker_is_a_messy_but_readable_workbook(tmp_path):
    out, summary = _gen(tmp_path)
    f = next((out / "raw" / "spreadsheets").rglob("*.xlsx"))
    wb = load_workbook(f)
    ws = wb.worksheets[0]
    assert str(ws["A1"].value).startswith("Lease Renewal Tracker")
    assert ws.cell(row=4, column=2).value == "Tenant"
    filled = [r for r in ws.iter_rows(min_row=5, values_only=True) if any(v is not None for v in r)]
    assert len(filled) == summary["tracker_rows"] > 0
    assert wb.sheetnames[1:] == ["Notes", "Lists"]


def test_us_market_generates(tmp_path):
    out, summary = _gen(tmp_path, market="us", scale=0.3)
    assert summary["landlord"] == "Kestrel Bay Properties"
    header = (out / "raw" / "pms" / "units").rglob("*.csv").__next__().read_text(encoding="utf-8").splitlines()[0]
    assert "rentable_area_sqft" in header


def test_refuses_to_wipe_a_folder_it_did_not_create(tmp_path):
    target = tmp_path / "precious"
    target.mkdir()
    (target / "thesis.docx").write_text("do not delete")
    with pytest.raises(SystemExit):
        run(Config(seed=1, scale=0.2, as_of=AS_OF), target)
    assert (target / "thesis.docx").exists()


def test_regenerating_replaces_only_its_own_output(tmp_path):
    out, _ = _gen(tmp_path)
    assert (out / MARKER).exists()
    run(Config(seed=8, scale=0.2, as_of=AS_OF), out)
    tags = {p.name.split("__")[-1] for p in (out / "raw").rglob("*.csv")}
    assert len(tags) == 1  # the old run's files are gone


def test_duckdb_can_load_the_raw_files(tmp_path):
    duckdb = pytest.importorskip("duckdb")
    out, summary = _gen(tmp_path)
    raw = (out / "raw").as_posix()
    con = duckdb.connect()
    n = con.execute(f"select count(*) from read_csv('{raw}/pms/leases/*/*.csv', all_varchar=true)").fetchone()[0]
    assert n == summary["rows_per_table"]["pms/leases"]
    v2 = con.execute(f"""select count(*) from read_json('{raw}/maintenance/work_orders/*/*.json',
                         union_by_name=true, maximum_object_size=50000000) where data is not null""").fetchone()[0]
    assert v2 > 0
