"""Writes files into a local folder that mirrors the S3 landing-zone layout.

    <out>/raw/<source>/<table>/ingest_date=YYYY-MM-DD/<file>__<run tag>.<ext>

The upload step copies <out>/raw to s3://<bucket>/raw unchanged.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import shutil
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

MARKER = ".seed_data_output"


@dataclass
class WrittenFile:
    path: Path
    source: str
    table: str
    rows: int


class Output:
    def __init__(self, root: Path, ingest_date: date, run_tag: str):
        self.root = root
        self.raw = root / "raw"
        self.truth = root / "_truth"
        self.ingest_date = ingest_date
        self.run_tag = run_tag
        self.files: list[WrittenFile] = []

    def prepare(self) -> None:
        """Empty the output folder, but only if this tool created it."""
        if self.root.exists() and any(self.root.iterdir()):
            if not (self.root / MARKER).exists():
                raise SystemExit(f"{self.root} is not empty and was not made by this tool. "
                                 "Pick another --out folder.")
            for child in self.root.iterdir():
                if child.name == MARKER:
                    continue
                shutil.rmtree(child) if child.is_dir() else child.unlink()
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / MARKER).write_text("Created by the Ame No Me seed data generator. Safe to delete.\n")

    def _path(self, source: str, table: str, stem: str, ext: str) -> Path:
        folder = self.raw / source / table / f"ingest_date={self.ingest_date.isoformat()}"
        folder.mkdir(parents=True, exist_ok=True)
        return folder / f"{stem}__{self.run_tag}.{ext}"

    def csv(self, source: str, table: str, stem: str, header: list[str], rows: list[list],
            encoding: str = "utf-8", line_end: str = "\n", preamble: list[list] | None = None,
            footer: list[list] | None = None) -> Path:
        """Write a CSV. preamble/footer are report title and total lines that old systems add."""
        path = self._path(source, table, stem, "csv")
        with open(path, "w", newline="", encoding=encoding) as f:
            writer = csv.writer(f, lineterminator=line_end)
            writer.writerows(preamble or [])
            writer.writerow(header)
            writer.writerows(rows)
            writer.writerows(footer or [])
        self.files.append(WrittenFile(path, source, table, len(rows)))
        return path

    def json(self, source: str, table: str, stem: str, payload: dict, rows: int) -> Path:
        path = self._path(source, table, stem, "json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        self.files.append(WrittenFile(path, source, table, rows))
        return path

    def xlsx(self, source: str, table: str, stem: str, workbook, rows: int) -> Path:
        """Save a workbook with fixed timestamps, so the same settings always give the same bytes."""
        path = self._path(source, table, stem, "xlsx")
        stamp = datetime(self.ingest_date.year, self.ingest_date.month, self.ingest_date.day)
        workbook.properties.created = workbook.properties.modified = stamp
        buf = io.BytesIO()
        workbook.save(buf)
        with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as src, \
                zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as dst:
            for item in src.infolist():
                data = src.read(item.filename)
                if item.filename == "docProps/core.xml":  # openpyxl stamps the save time here
                    data = re.sub(rb"(<dcterms:modified[^>]*>)[^<]*", rb"\g<1>" + stamp.strftime(
                        "%Y-%m-%dT%H:%M:%SZ").encode(), data)
                fixed = zipfile.ZipInfo(item.filename, date_time=stamp.timetuple()[:6])
                fixed.compress_type = zipfile.ZIP_DEFLATED
                dst.writestr(fixed, data)
        self.files.append(WrittenFile(path, source, table, rows))
        return path

    def truth_csv(self, name: str, header: list[str], rows: list[list]) -> Path:
        self.truth.mkdir(parents=True, exist_ok=True)
        path = self.truth / f"{name}.csv"
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(header)
            writer.writerows(rows)
        return path

    def manifest(self, config: dict, summary: dict) -> Path:
        files = []
        for wf in self.files:
            data = wf.path.read_bytes()
            files.append({
                "key": "raw/" + wf.path.relative_to(self.raw).as_posix(),
                "source": wf.source,
                "table": wf.table,
                "rows": wf.rows,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            })
        folder = self.raw / "_manifests"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"seed_run__{self.run_tag}.json"
        payload = {"generator": "amenome-seed-data", "run_tag": self.run_tag, "config": config,
                   "summary": summary, "files": files}
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        return path
