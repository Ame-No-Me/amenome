"""Source 2: the accounting system's receivables ledger, exported monthly as CSV.

It has its own customer codes and contract references, so it doesn't join to
the PMS without cleaning. The landlord switched accounting software partway
through, so older monthly files use the old layout (title line, Debit/Credit
columns, a totals line at the bottom) and newer ones use the new layout.
"""

from __future__ import annotations

import zlib
from datetime import date, timedelta

from .mess import Mess
from .output import Output
from .world import LedgerEntry, World, add_months, fiscal_year, iter_months, month_end

SOURCE = "accounting"
V2_TYPE_VARIANTS = {
    "PAYMENT": ("Payment", "PMT", "receipt"), "INVOICE": ("Invoice", "INV"), "LATE_FEE": ("Late Fee", "INTEREST"),
    "CREDIT_NOTE": ("Credit Note", "CN"), "DEPOSIT": ("Security Deposit", "SD"), "DEPOSIT_REFUND": ("SD Refund",),
    "REVERSAL": ("Reversal", "BOUNCE"), "DEPOSIT_ADJUSTMENT": ("SD Adjustment", "JV"),
}
VOUCHER_PREFIX = {"Sales": "SL", "Receipt": "RC", "Debit Note": "DN", "Credit Note": "CN", "Journal": "JV",
                  "Payment": "PY", "Invoice": "IN", "Charge": "CH", "Credit Memo": "CM", "Refund": "RF",
                  "Journal Entry": "JE"}


def _stable(key: str, n: int) -> int:
    """A fixed pseudo-random number per key, so a system always spells a customer the same way."""
    return zlib.crc32(key.encode()) % n


def migration_month(world: World) -> date:
    start = add_months(world.window_start, 3)
    m = start
    while m.month != world.market.fy_start_month:
        m = add_months(m, 1)
    return m if m < add_months(world.window_start, 18) else add_months(world.window_start, 6)


def customer_name(world: World, tenant) -> str:
    variants = dict(world.market.company_suffixes).get(tenant.suffix, ())
    style = _stable(tenant.tenant_id, 10)
    if style <= 3:
        return f"{tenant.base_name} {variants[-1] if variants else tenant.suffix}".upper()
    if style <= 5 and variants:
        return f"{tenant.base_name} {variants[0]}"
    if style == 6 and world.market.key == "in":
        return f"M/s {tenant.legal_name}"
    return tenant.legal_name


def write(world: World, mess: Mess, out: Output) -> dict:
    m = world.market
    local = m.local_date_fmt

    # customer master ----------------------------------------------------------
    first_lease = {}
    rent_total: dict[str, float] = {}
    for lz in sorted(world.leases, key=lambda x: x.start):
        first_lease.setdefault(lz.tenant.tenant_id, lz)
        rent_total[lz.tenant.tenant_id] = rent_total.get(lz.tenant.tenant_id, 0) + lz.base_rent
    header = ["customer_code", "customer_name", "tax_registration_no", "billing_city", "payment_terms_days",
              "credit_limit", "status", "created_on"]
    rows, extra_codes = [], {}
    next_code = 99001
    for t in world.tenants:
        lz = first_lease.get(t.tenant_id)
        if lz is None:
            continue
        name = customer_name(world, t)
        stopped = t.distress_from is not None and t.distress_from <= world.as_of
        status = "On Hold" if stopped and _stable(t.tenant_id + "hold", 10) < 4 else "Active"
        if all(x.status in ("Expired", "Terminated") for x in world.leases if x.tenant is t):
            status = "Inactive"
        city = lz.unit.prop.city
        row = [t.customer_code, mess.typo(name, 0.02), mess.blank(t.tax_id or "", 0.08),
               mess.variant(city.name, city.aliases, 0.2), lz.due_day,
               f"{round(rent_total[t.tenant_id] * 3, -3):.2f}", status,
               mess.date_text(lz.start - timedelta(days=_stable(t.tenant_id, 20)), local, 0.05)]
        rows.append(row)
        if mess.on(0.015):  # same customer opened twice under two codes
            code = f"CU{next_code}"
            next_code += 1
            extra_codes[t.tenant_id] = code
            rows.append([code, mess.name_variant(t.base_name, t.suffix, 0, force=True), "", row[3], row[4],
                         row[5], "Active", mess.date_text(world.as_of - timedelta(days=200), local)])
            mess.log(SOURCE, "customers", code, "duplicate_entity", f"same customer as {t.customer_code}")
    out.csv(SOURCE, "customers", "customers", header, rows)

    # monthly ledger exports -------------------------------------------------------
    switch = migration_month(world)
    by_month: dict[date, list[LedgerEntry]] = {}
    for e in world.ledger:
        by_month.setdefault(e.posted_on.replace(day=1), []).append(e)
    counters: dict[tuple[str, str], int] = {}
    for month in iter_months(world.window_start, world.as_of - timedelta(days=1)):
        entries = by_month.get(month, [])
        if month < switch:
            _write_v1(world, mess, out, month, entries, counters, extra_codes)
        else:
            _write_v2(world, mess, out, month, entries, counters, extra_codes)
    return {"switch_month": switch.isoformat(), "extra_codes": extra_codes}


def _code(e: LedgerEntry, extra_codes: dict) -> str:
    alt = extra_codes.get(e.tenant.tenant_id)
    if alt and _stable(f"{e.entry_no}", 10) < 3:
        return alt
    return e.tenant.customer_code


def _contract_ref(mess: Mess, e: LedgerEntry) -> str:
    if e.lease is None:
        return ""
    ref = e.lease.contract_ref
    if mess.on(0.03):
        mess.counts["reference_format"] += 1
        _, year, seq = ref.split("/")
        ref = mess.choice([f"LSE-{year}-{seq}", f"LSE/{year}/{int(seq)}", f"{year}/{seq}", ref.lower(),
                           f"LSE/{year}/{seq} "])
    return mess.blank(ref, 0.01)


def _narration(world: World, e: LedgerEntry, old: bool) -> str:
    us = world.market.key == "us"
    unit = e.lease.unit.unit_number if e.lease else ""
    period = e.period.strftime("%b %Y") if e.period else ""
    if e.kind == "INVOICE":
        if old:
            tax = "" if us else " (incl. GST)"
            return f"Being rent & CAM charges for {period}, unit {unit}{tax}"
        return f"Rent+CAM {e.period:%b-%Y}"
    if e.kind == "PAYMENT":
        if old:
            return f"Recd. vide {e.method} {e.reference}" if not us else f"Payment received - {e.method} #{e.reference}"
        return f"{e.method} {e.reference}"
    return {
        "LATE_FEE": "Interest on delayed payment" if not us else "Late charge",
        "CREDIT_NOTE": "Waiver of interest as approved by asset manager" if old else "Late fee waived",
        "DEPOSIT": "Interest free security deposit received" if not us else "Security deposit received",
        "DEPOSIT_REFUND": "Refund of security deposit on vacating premises",
        "REVERSAL": f"Cheque no. {e.reference} returned unpaid, reversal" if old else f"Returned {e.reference}",
        "DEPOSIT_ADJUSTMENT": "Security deposit adjusted against outstanding dues",
    }[e.kind]


def _voucher_no(world: World, e: LedgerEntry, label: str, counters: dict) -> str:
    fy = fiscal_year(e.posted_on, world.market.fy_start_month)
    key = (label, fy)
    counters[key] = counters.get(key, 0) + 1
    return f"{VOUCHER_PREFIX.get(label, label)}/{fy}/{counters[key]:05d}"


def _write_v1(world, mess, out, month, entries, counters, extra_codes) -> None:
    m = world.market
    header = ["Voucher No", "Date", "Voucher Type", "Party Code", "Party Name", "Contract Ref", "Property",
              "Narration", "Debit", "Credit"]
    rows, total_dr, total_cr = [], 0.0, 0.0
    zero = mess.choice(["", "0.00", "0", "-"]) if mess.k else ""
    for e in entries:
        label = m.voucher_types[e.kind]
        amount = mess.money_text(e.amount, 0.08)
        debit, credit = (amount, zero) if e.is_debit else (zero, amount)
        total_dr += e.amount if e.is_debit else 0
        total_cr += 0 if e.is_debit else e.amount
        prop = e.lease.unit.prop.name if e.lease else ""
        posted = mess.date_text(e.posted_on, m.local_date_fmt.replace("/", "-"), 0.03)
        row = [_voucher_no(world, e, label, counters), posted, label, _code(e, extra_codes),
               customer_name(world, e.tenant), _contract_ref(mess, e), prop, _narration(world, e, old=True),
               debit, credit]
        rows.append(row)
        if mess.on(0.006):
            rows.append(list(row))
            mess.log(SOURCE, "ledger_entries", row[0], "duplicate_row", "voucher exported twice")
    first, last = month, min(month_end(month), world.as_of - timedelta(days=1))
    title = [[f"{m.landlord} - Debtors Ledger, Period: {first.strftime(m.local_date_fmt)} to "
              f"{last.strftime(m.local_date_fmt)}"]]
    footer = [["", "", "", "", "", "", "", "Grand Total", f"{total_dr:.2f}", f"{total_cr:.2f}"]]
    out.csv(SOURCE, "ledger_entries", f"ledger_entries_{month:%Y-%m}", header, rows,
            encoding="utf-8-sig", line_end="\r\n", preamble=title, footer=footer)
    mess.log(SOURCE, "ledger_entries", f"{month:%Y-%m}", "report_layout", "title line above header, totals line at end")


def _write_v2(world, mess, out, month, entries, counters, extra_codes) -> None:
    m = world.market
    header = ["entry_id", "posting_date", "entry_type", "customer_code", "customer_name", "contract_ref",
              "property_code", "unit_ref", "description", "rent_amount", "cam_amount", "tax_amount", "amount",
              "dr_cr", "currency", "payment_method", "reference_no", "invoice_no", "period"]
    rows = []
    for e in entries:
        kind = mess.variant(e.kind, V2_TYPE_VARIANTS.get(e.kind, ()), 0.05)
        amount, drcr = f"{e.amount:.2f}", "DR" if e.is_debit else "CR"
        if mess.on(0.01):
            amount, drcr = (f"{e.amount:.2f}" if e.is_debit else f"{-e.amount:.2f}"), ""
            mess.counts["sign_convention"] += 1
        ref = _contract_ref(mess, e)
        if ref and mess.on(0.002):
            ref = f"LSE/{e.posted_on.year}/{mess.rng.randint(8000, 9999)}"
            mess.log(SOURCE, "ledger_entries", f"E{e.entry_no:07d}", "orphan_reference",
                     f"contract_ref {ref} not found")
        unit_ref = ""
        if e.lease:
            u = e.lease.unit
            unit_ref = mess.variant(u.unit_number, (f"{u.prop.code}/{u.unit_number}", f"Unit {u.unit_number}"), 0.15)
        doc_prefix = {"INVOICE": "INV", "LATE_FEE": "DN", "CREDIT_NOTE": "CN"}.get(e.kind)
        invoice_no = _voucher_no(world, e, doc_prefix, counters) if doc_prefix else ""
        is_inv = e.kind == "INVOICE"
        name = customer_name(world, e.tenant)
        if mess.on(0.03):  # typed by hand instead of picked from the customer list
            name = mess.name_variant(e.tenant.base_name, e.tenant.suffix, 0, force=True)
        row = [f"E{e.entry_no:07d}", mess.date_text(e.posted_on, "%Y-%m-%d", 0.02), kind,
               _code(e, extra_codes), name, ref,
               e.lease.unit.prop.code if e.lease else "", unit_ref, _narration(world, e, old=False),
               f"{e.rent:.2f}" if is_inv else "", f"{e.cam:.2f}" if is_inv else "",
               f"{e.tax:.2f}" if is_inv and m.tax_rate else "", amount, drcr, mess.blank(m.currency, 0.02),
               e.method or "", e.reference or "", invoice_no, f"{e.period:%Y-%m}" if e.period else ""]
        rows.append(row)
        if mess.on(0.006):
            rows.append(list(row))
            mess.log(SOURCE, "ledger_entries", row[0], "duplicate_row", "entry exported twice")
    out.csv(SOURCE, "ledger_entries", f"ledger_entries_{month:%Y-%m}", header, rows)
