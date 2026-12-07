"""Builds the fake landlord's world and writes every source system's raw files."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

from . import __version__, accounting, maintenance, pms, tracker, truth
from .markets import MARKETS
from .mess import Mess
from .output import Output
from .world import build_world


@dataclass(frozen=True)
class Config:
    seed: int = 42
    scale: float = 1.0
    market: str = "in"
    mess: int = 1
    as_of: date = date.today()

    def as_dict(self) -> dict:
        d = asdict(self)
        d["as_of"] = self.as_of.isoformat()
        d["generator_version"] = __version__
        return d

    @property
    def run_tag(self) -> str:
        """Same settings give the same tag, so re-uploading a run never creates copies."""
        digest = hashlib.sha1(json.dumps(self.as_dict(), sort_keys=True).encode()).hexdigest()[:6]
        return f"s{self.seed}-{digest}"


def run(cfg: Config, out_dir: Path) -> dict:
    if cfg.market not in MARKETS:
        raise SystemExit(f"Unknown market {cfg.market!r}. Use one of: {', '.join(MARKETS)}")
    if not 0.1 <= cfg.scale <= 20:
        raise SystemExit("--scale must be between 0.1 and 20")
    market = MARKETS[cfg.market]
    world = build_world(market, cfg.seed, cfg.scale, cfg.as_of)
    mess = Mess(cfg.mess, cfg.seed, market)
    out = Output(out_dir, cfg.as_of, cfg.run_tag)
    out.prepare()

    pms_info = pms.write(world, mess, out)
    acc_info = accounting.write(world, mess, out)
    mnt_info = maintenance.write(world, mess, out)
    trk_info = tracker.write(world, mess, out)
    truth_info = truth.write(world, mess, out, pms_info, acc_info)

    rows = Counter()
    for f in out.files:
        rows[f"{f.source}/{f.table}"] += f.rows
    summary = {
        "landlord": market.landlord,
        "history_from": world.window_start.isoformat(),
        "world": {"properties": len(world.properties), "units": len(world.units), "tenants": len(world.tenants),
                  "leases": len(world.leases), "ledger_entries": len(world.ledger),
                  "work_orders": len(world.work_orders)},
        "rows_per_table": dict(sorted(rows.items())),
        "files": len(out.files),
        "bytes": sum(f.path.stat().st_size for f in out.files),
        "accounting_layout_change": acc_info["switch_month"],
        "maintenance_api_change": mnt_info["api_change_month"],
        "tracker_rows": trk_info["rows"],
        "injected_row_issues": dict(Counter(i["issue"] for i in mess.issues)),
        "injected_cell_issues": dict(mess.counts),
        **truth_info,
    }
    out.manifest(cfg.as_dict(), summary)
    return summary
