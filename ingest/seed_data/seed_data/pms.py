"""Source 1: the property management system (PMS), exported nightly as CSV.

It is the system of record for buildings, units, tenants and leases.
"""

from __future__ import annotations

from datetime import timedelta

from .mess import Mess
from .output import Output
from .world import World

SOURCE = "pms"
TYPE_LABELS = {
    "office": ("Office", ("OFFICE", "office", "Commercial Office", "Off.")),
    "retail": ("Retail", ("RETAIL", "Mall", "Shopping Centre", "retail")),
    "industrial": ("Industrial", ("Warehouse", "Logistics", "INDUSTRIAL", "Ind.")),
    "mixed_use": ("Mixed Use", ("Mixed-Use", "MIXED USE", "Mixed", "Commercial")),
}
UNIT_LABELS = {
    "office": ("Office", ("OFFICE", "office", "Office Space")),
    "retail_inline": ("Retail", ("Shop", "RETAIL", "Retail Store")),
    "retail_anchor": ("Anchor", ("Anchor Store", "ANCHOR", "Hypermarket")),
    "kiosk": ("Kiosk", ("KIOSK", "Cart", "kiosk")),
    "warehouse": ("Warehouse", ("WAREHOUSE", "Shed", "Godown")),
    "storage": ("Storage", ("Store Room", "STORAGE", "Basement Storage")),
}
FLOOR_VARIANTS = {"G": ("Ground", "GF", "0"), "LG": ("Lower Ground", "LGF", "-1"), "B1": ("Basement 1", "-1", "B")}
NULLS = ("", "", "", "NULL", "N/A")


def _unit_status(world: World, unit, leases_by_unit) -> str:
    as_of = world.as_of
    for lease in leases_by_unit.get(unit.unit_id, []):
        if lease.status == "Holdover" or (lease.status == "Active" and lease.start <= as_of):
            return "Occupied"
        if lease.status == "Pending":
            return "Under Fitout" if (lease.start - as_of).days < 45 else "Vacant"
    return "Vacant"


def write(world: World, mess: Mess, out: Output) -> dict:
    m, as_of = world.market, world.as_of
    iso = "%Y-%m-%d"
    us = m.key == "us"

    # properties -----------------------------------------------------------
    header = ["property_id", "property_code", "property_name", "property_type", "address_line_1", "locality",
              "city", "state", "postal_code", "country", "leasable_area_sqft", "year_built", "acquisition_date",
              "owner_entity", "property_manager", "manager_email", "status", "last_modified"]
    rows = []
    for p in world.properties:
        canonical, variants = TYPE_LABELS[p.ptype]
        postal = p.pincode
        if us and postal.startswith("0") and mess.on(0.5):
            postal = postal.lstrip("0")  # what Excel does to zip codes
            mess.counts["leading_zero_lost"] += 1
        rows.append([
            p.property_id, p.code, mess.typo(p.name, 0.02), mess.variant(canonical, variants, 0.25),
            mess.spaces(p.address), p.locality, mess.variant(p.city.name, p.city.aliases, 0.25), p.city.state,
            mess.blank(postal, 0.05, NULLS), "USA" if us else mess.variant("India", ("IN", "IND", "india"), 0.1),
            mess.blank(mess.number_text(p.leasable_area, 0.15), 0.04, NULLS),
            mess.blank(str(p.year_built), 0.08, NULLS + ("unknown",)),
            mess.date_text(p.acquired_on, iso, 0.1), p.owner_entity, p.manager_name,
            mess.email_text(p.manager_email), mess.recase(p.status, 0.1),
            f"{as_of - timedelta(days=mess.rng.randint(1, 400))} "
            f"0{mess.rng.randint(1, 9)}:{mess.rng.randint(10, 59)}:00",
        ])
    rows = _duplicate_rows(mess, rows, "properties", 0.04, key_col=0)
    out.csv(SOURCE, "properties", "properties", header, rows)
    known_props = {p.property_id for p in world.properties}

    # units ------------------------------------------------------------------
    leases_by_unit: dict[int, list] = {}
    for lease in world.leases:
        leases_by_unit.setdefault(lease.unit.unit_id, []).append(lease)
    big, small = ("rentable_area_sqft", "usable_area_sqft") if us else ("chargeable_area_sqft", "carpet_area_sqft")
    header = ["unit_id", "property_id", "unit_no", "floor", "unit_type", big, small, "status", "created_at",
              "updated_at"]
    rows = []
    for u in world.units:
        canonical, variants = UNIT_LABELS[u.utype]
        prop_id = u.prop.property_id
        if mess.on(0.006):
            prop_id = f"P{mess.rng.randint(900, 999)}"
            mess.log(SOURCE, "units", str(u.unit_id), "orphan_reference", f"property_id {prop_id} does not exist")
        area = u.area
        if mess.on(0.004):
            area = mess.rng.choice([area * 10, 0, -area])
            mess.log(SOURCE, "units", str(u.unit_id), "impossible_value", f"area {area}")
        load = mess.rng.uniform(1.1, 1.2) if us else mess.rng.uniform(1.3, 1.45)
        status = _unit_status(world, u, leases_by_unit)
        if mess.on(0.03):
            stale = {"Occupied": "Vacant", "Vacant": "Occupied", "Under Fitout": "Vacant"}[status]
            mess.log(SOURCE, "units", str(u.unit_id), "status_conflict", f"says {stale}, leases say {status}")
            status = stale
        floor = u.floor
        if floor in FLOOR_VARIANTS:
            floor = mess.variant(floor, FLOOR_VARIANTS[floor], 0.15)
        created = u.prop.acquired_on + timedelta(days=mess.rng.randint(0, 60))
        rows.append([
            u.unit_id, prop_id, mess.spaces(u.unit_number, 0.03), floor, mess.variant(canonical, variants, 0.08),
            area, mess.blank(round(u.area / load), 0.1, NULLS), mess.recase(status, 0.05),
            mess.date_text(created, iso, 0.05), f"{as_of - timedelta(days=mess.rng.randint(1, 900))}",
        ])
    rows = _duplicate_rows(mess, rows, "units", 0.008, key_col=0)
    out.csv(SOURCE, "units", "units", header, rows)

    # tenants ----------------------------------------------------------------
    tax_col = "ein" if us else "gstin"
    header = ["tenant_id", "tenant_name", "trading_as", "industry", tax_col, "contact_person", "contact_email",
              "contact_phone", "credit_rating", "created_on", "is_active"]
    active_tenants = {lz.tenant.tenant_id for lz in world.leases if lz.status in ("Active", "Holdover", "Pending")}
    rows, duplicates = [], {}
    next_n = len(world.tenants) + 1
    for t in world.tenants:
        tax = t.tax_id or ""
        if tax and mess.on(0.02):
            tax = mess.rng.choice([tax.lower(), tax[:-1], tax.replace("Z", "2")])
            mess.counts["malformed_tax_id"] += 1
        active = t.tenant_id in active_tenants
        row = [
            t.tenant_id, mess.typo(mess.spaces(t.legal_name), 0.01), mess.blank(t.trading_name, 0.1, NULLS),
            mess.variant(t.industry, (t.industry.upper(), t.industry.lower()), 0.05),
            mess.blank(tax, 0.05, NULLS), t.contact_name, mess.email_text(t.contact_email),
            mess.phone_text(t.contact_phone), mess.blank(t.credit_rating, 0.1, NULLS),
            mess.date_text(t.created_on, iso, 0.06),
            mess.variant("Y" if active else "N", ("TRUE", "1", "Yes") if active else ("FALSE", "0", "No"), 0.1),
        ]
        rows.append(row)
        if mess.on(0.03):  # the same company typed in again as a new tenant
            dup_id = f"T{next_n:05d}"
            next_n += 1
            duplicates[t.tenant_id] = dup_id
            dup = list(row)
            dup[0] = dup_id
            dup[1] = mess.name_variant(t.base_name, t.suffix, 0, force=True)
            dup[4] = mess.choice([tax, "", ""])
            dup[6] = mess.choice([t.contact_email, ""])
            dup[9] = mess.date_text(t.created_on + timedelta(days=mess.rng.randint(100, 900)), iso)
            rows.append(dup)
            mess.log(SOURCE, "tenants", dup_id, "duplicate_entity", f"same company as {t.tenant_id}")
    rows = _duplicate_rows(mess, rows, "tenants", 0.01, key_col=0)
    out.csv(SOURCE, "tenants", "tenants", header, rows)

    # leases -----------------------------------------------------------------
    header = ["lease_id", "unit_id", "tenant_id", "lease_start_date", "lease_end_date", "starting_monthly_rent",
              "current_monthly_rent", "currency", "cam_charges_monthly", "security_deposit", "escalation_pct",
              "escalation_frequency_months", "lock_in_period_months", "notice_period_months", "renewal_option",
              "rent_due_day", "status", "signed_date", "termination_date"]
    rows = []
    reassigned = set()
    for lz in world.leases:
        tenant_id = lz.tenant.tenant_id
        if tenant_id in duplicates and tenant_id not in reassigned:
            reassigned.add(tenant_id)
            tenant_id = duplicates[tenant_id]  # this lease got attached to the duplicate record
        elif mess.on(0.004):
            tenant_id = f"T{mess.rng.randint(90000, 99999)}"
            mess.log(SOURCE, "leases", lz.lease_id, "orphan_reference", f"tenant_id {tenant_id} does not exist")
        start, end = lz.start, lz.end
        if mess.on(0.005):
            start, end = end, start
            mess.log(SOURCE, "leases", lz.lease_id, "impossible_value", "end date before start date")
        current = lz.rent_on(min(as_of, lz.billing_end(as_of)), m.rent_round)
        if mess.on(0.003):
            current = current * mess.rng.choice([10, 0.1])
            mess.log(SOURCE, "leases", lz.lease_id, "outlier", f"current rent {current:.2f} is off by 10x")
        esc = f"{lz.escalation_pct:g}"
        if mess.on(0.2):
            esc = mess.rng.choice([f"{lz.escalation_pct:g}%", f"{lz.escalation_pct / 100:g}"])
            mess.counts["mixed_percent_format"] += 1
        freq = str(lz.escalation_every)
        if mess.on(0.1):
            freq = {12: "Annual", 36: "Every 3 years"}.get(lz.escalation_every, freq)
            mess.counts["label_variant"] += 1
        status = lz.status
        if status == "Holdover":
            status = mess.variant(status, ("Active", "Expired", "Month to Month"), 0.6)
        renew = mess.variant("Yes" if lz.renewal_option else "No",
                             ("Y", "TRUE", "1") if lz.renewal_option else ("N", "FALSE", "0", ""), 0.15)
        rows.append([
            lz.lease_id, lz.unit.unit_id, tenant_id, mess.date_text(start, iso, 0.08),
            mess.blank(mess.date_text(end, iso, 0.08), 0.01, NULLS),
            mess.money_text(lz.base_rent, 0.1), mess.money_text(current, 0.15),
            mess.blank(m.currency, 0.08, NULLS), mess.money_text(lz.cam_monthly, 0.1),
            mess.blank(mess.money_text(lz.deposit, 0.1), 0.03, NULLS), esc, freq,
            "" if lz.lock_in_months is None else mess.blank(str(lz.lock_in_months), 0.05, NULLS),
            lz.notice_months, renew, lz.due_day, mess.recase(status, 0.1),
            mess.date_text(lz.signed_on, iso, 0.08), mess.date_text(lz.terminated_on, iso, 0.08),
        ])
    rows = _duplicate_rows(mess, rows, "leases", 0.008, key_col=0)
    out.csv(SOURCE, "leases", "leases", header, rows)
    return {"tenant_duplicates": duplicates, "known_properties": known_props}


def _duplicate_rows(mess: Mess, rows: list[list], table: str, p: float, key_col: int) -> list[list]:
    result = []
    for row in rows:
        result.append(row)
        if mess.on(p):
            result.append(list(row))
            mess.log(SOURCE, table, str(row[key_col]), "duplicate_row", "exact copy of another row")
    return result
