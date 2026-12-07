"""The answer key, written to <out>/_truth (kept local, not uploaded).

Use it to check the cleaning pipeline later: did it link the same tenant across
systems, catch the injected errors, and get the arrears right?
"""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from .accounting import customer_name
from .mess import Mess
from .output import Output
from .world import World


def write(world: World, mess: Mess, out: Output, pms_info: dict, acc_info: dict) -> dict:
    as_of = world.as_of
    out.truth_csv("properties", ["property_id", "property_code", "name", "type", "city", "maintenance_site_id"],
                  [[p.property_id, p.code, p.name, p.ptype, p.city.name, p.site_id] for p in world.properties])

    balance: dict[str, float] = defaultdict(float)
    not_due: dict[str, float] = defaultdict(float)
    for e in world.ledger:
        if e.kind in ("DEPOSIT", "DEPOSIT_REFUND"):
            continue  # deposits are held money, not rent
        balance[e.tenant.tenant_id] += e.amount if e.is_debit else -e.amount
        if e.kind == "INVOICE" and e.period + timedelta(days=e.lease.due_day - 1) >= as_of - timedelta(days=30):
            not_due[e.tenant.tenant_id] += e.amount  # not due yet, or due less than 30 days ago
    overdue = {k: max(0.0, v - not_due[k]) for k, v in balance.items()}

    dups, extra = pms_info["tenant_duplicates"], acc_info["extra_codes"]
    out.truth_csv(
        "tenants",
        ["tenant_id", "pms_duplicate_id", "customer_code", "accounting_duplicate_code", "legal_name",
         "accounting_name", "trading_name", "tax_id", "payment_behaviour", "stopped_paying_from",
         "balance_as_of", "overdue_30_plus_days"],
        [[t.tenant_id, dups.get(t.tenant_id, ""), t.customer_code, extra.get(t.tenant_id, ""), t.legal_name,
          customer_name(world, t), t.trading_name, t.tax_id or "", t.behaviour,
          t.distress_from.isoformat() if t.distress_from else "", f"{balance.get(t.tenant_id, 0.0):.2f}",
          f"{overdue.get(t.tenant_id, 0.0):.2f}"]
         for t in world.tenants])

    out.truth_csv(
        "leases",
        ["lease_id", "contract_ref", "unit_id", "property_id", "tenant_id", "start", "end", "terminated_on",
         "status", "current_monthly_rent"],
        [[lz.lease_id, lz.contract_ref, lz.unit.unit_id, lz.unit.prop.property_id, lz.tenant.tenant_id,
          lz.start.isoformat(), lz.end.isoformat(), lz.terminated_on.isoformat() if lz.terminated_on else "",
          lz.status, f"{lz.rent_on(min(as_of, lz.billing_end(as_of)), world.market.rent_round):.2f}"]
         for lz in world.leases])

    out.truth_csv("injected_issues", ["source", "table", "record_key", "issue", "detail"],
                  [[i["source"], i["table"], i["record_key"], i["issue"], i["detail"]] for i in mess.issues])
    return {"tenants_overdue_30_plus_days": sum(1 for v in overdue.values() if v > 1),
            "overdue_30_plus_days_total": round(sum(overdue.values()), 2)}
