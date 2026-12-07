"""Source 4: the asset managers' lease renewal tracker, a hand-kept Excel file.

It has a title block above the header, informal tenant names instead of IDs,
several units in one row, dates typed as text, rents like "4.5L", colour
coding that no system can read, and rows nobody updated.
"""

from __future__ import annotations

import zlib
from datetime import date, timedelta

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from .markets import format_number
from .mess import Mess
from .output import Output
from .world import World, add_months, fiscal_year

SOURCE = "spreadsheets"
TABLE = "lease_renewal_tracker"
BROKERS = ("Direct", "Direct", "PrimeSpace Advisors", "UrbanNest Realty", "Keystone Brokers", "Northstar Leasing")
FILLS = {"risk": "FFC7CE", "good": "C6EFCE", "watch": "FFEB9C"}


def _stable(key: str, n: int) -> int:
    return zlib.crc32(key.encode()) % n


def _short_rent(value: float, market) -> str:
    if market.key == "in":
        if value >= 100000:
            return f"{value / 100000:.2f}".rstrip("0").rstrip(".") + "L"
        return f"{value / 1000:.0f}K"
    return f"${value / 1000:.1f}k"


def write(world: World, mess: Mess, out: Output) -> dict:
    m, as_of = world.market, world.as_of
    us = m.key == "us"
    managers = ["Megan", "Josh", "Carlos", "Dana"] if us else ["Priya", "Rahul", "Ananya", "Vikram"]

    # which leases the team is tracking: current ones that end within a year, plus holdovers
    groups: dict[tuple[str, str], list] = {}
    for lz in world.leases:
        if lz.status not in ("Active", "Holdover"):
            continue
        if not (as_of - timedelta(days=240) <= lz.end <= add_months(as_of, 12)):
            continue
        groups.setdefault((lz.tenant.tenant_id, lz.unit.prop.property_id), []).append(lz)
    # plus a few rows nobody cleaned up: tenants that have already left
    stale = [lz for lz in world.leases if lz.status in ("Expired", "Terminated")
             and as_of - timedelta(days=200) <= (lz.terminated_on or lz.end) < as_of]
    stale_rows = [lz for lz in stale if mess.on(0.08)]

    wb = Workbook()
    wb.properties.creator, wb.properties.lastModifiedBy = managers[0], managers[1]
    ws = wb.active
    fy = fiscal_year(add_months(as_of, 3), m.fy_start_month)
    ws.title = f"Renewals FY{fy[-2:]}" if not us else f"Renewals {fy}"
    headers = (["#", "Tenant", "Property", "Suite(s)", "RSF", "Current Rent ($/mo)", "Lease Expiration",
                "Option Notice Deadline", "Notice Sent?", "Notice Date", "Proposed Rent ($/RSF/yr)",
                "Tenant Response", "Broker", "Status", "Comments", "Asset Manager"] if us else
               ["S.No", "Tenant", "Property", "Unit(s)", "Area (sq ft)", "Current Rent (Rs/month)", "Lease Expiry",
                "Lock-in Ends", "Notice Sent?", "Notice Date", "Proposed Rent (Rs/sq ft)", "Tenant Response",
                "Broker", "Status", "Comments", "AM"])
    ws["A1"] = f"Lease Renewal Tracker - FY {fy}"
    ws["A1"].font = Font(bold=True, size=14)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    updated = as_of - timedelta(days=_stable(str(as_of), 9) + 1)
    ws["A2"] = f"Last updated: {updated.strftime(m.local_date_fmt)} by {managers[0]}"
    for col, h in enumerate(headers, start=1):
        ws.cell(row=4, column=col, value=h).font = Font(bold=True)

    row_no, serial, written = 5, 1, 0
    ordered = sorted(groups.values(), key=lambda ls: min(x.end for x in ls))
    for leases in ordered + [[lz] for lz in stale_rows]:
        lz0 = leases[0]
        t, p = lz0.tenant, lz0.unit.prop
        is_stale = lz0.status in ("Expired", "Terminated")
        expiry = min(x.end for x in leases)
        days_left = (expiry - as_of).days
        current = sum(x.rent_on(min(as_of, x.billing_end(as_of)), m.rent_round) for x in leases)
        area = sum(x.unit.area for x in leases)
        distressed = t.distress_from is not None
        notice_due = days_left <= max(x.notice_months for x in leases) * 30 + 60

        style = _stable(t.tenant_id, 4)
        tenant_name = [t.trading_name, t.base_name, t.legal_name, f"{t.trading_name} ({p.city.code})"][style]
        prop_name = [p.name, p.name.split()[0], p.code][_stable(p.property_id, 3)]
        units = ", ".join(sorted(x.unit.unit_number for x in leases))

        if is_stale:
            status, response = "Negotiating", "Asked for discount"
            mess.log(SOURCE, TABLE, f"row {row_no}", "stale_record", f"{lz0.lease_id} already ended, row still open")
        elif lz0.status == "Holdover":
            status, response = "Holdover", mess.choice(["Negotiating", "No response", "Wants short extension"])
        elif distressed:
            status = mess.choice(["Notice sent", "Vacating", "Negotiating"]) if notice_due else "Not started"
            response = mess.choice(["No response", "Will vacate", "Asked for rent waiver"]) if notice_due else ""
        elif notice_due:
            status = ["Negotiating", "LOI signed", "Legal review", "Renewed", "Notice sent"][_stable(lz0.lease_id, 5)]
            response = {"Renewed": "Accepted", "LOI signed": "Accepted", "Legal review": "Accepted"}.get(
                status, mess.choice(["Negotiating", "Asked for discount", "Reviewing"]))
        else:
            status, response = "Not started", ""
        sent = notice_due and status != "Not started"
        notice_date = expiry - timedelta(days=max(x.notice_months for x in leases) * 30 + _stable(t.tenant_id, 40))
        if notice_date > as_of:
            notice_date = as_of - timedelta(days=_stable(lz0.lease_id, 20) + 1)

        rate_now = current / area * (12 if us else 1)
        proposed = round(rate_now * (1.05 + _stable(lz0.lease_id, 10) / 100), 0) if sent else None
        comments = []
        if distressed:
            comments.append(mess.choice(["Payment delays last few months - check with finance",
                                         "Tenant unhappy with maintenance, wants rent freeze",
                                         "Legal notice for arrears under discussion"]))
        if area > 30000 and not distressed and _stable(t.tenant_id, 3) == 0:
            comments.append("Expansion interest, wants adjacent space")
        if status == "Holdover":
            comments.append("Lease expired, still in occupation. Need holdover letter")
        if not comments and _stable(lz0.lease_id, 4) == 0:
            comments.append(mess.choice(["Board approval pending", "Waiting for revised drawings",
                                         "Broker pushing for 3 months rent free", "Call scheduled next week"]))

        lock_in = None
        if us:
            lock_in = expiry - timedelta(days=lz0.notice_months * 30)
        elif lz0.lock_in_months:
            lock_in = add_months(lz0.start, lz0.lock_in_months)

        values = [
            serial,
            mess.recase(mess.spaces(tenant_name), 0.08),
            prop_name,
            mess.variant(units, (units.replace(", ", "/"), f"{len(leases)} units" if len(leases) > 1 else units), 0.1),
            area if not mess.on(0.08) else f"{format_number(area, m, 0)} sft",
            _rent_cell(mess, current, m),
            _date_cell(mess, expiry, m, 0.25),
            _date_cell(mess, lock_in, m, 0.2) if lock_in else None,
            _yes_no(mess, sent),
            _date_cell(mess, notice_date, m, 0.3) if sent else None,
            proposed,
            response or None,
            BROKERS[_stable(t.tenant_id + p.property_id, len(BROKERS))],
            status,
            "; ".join(comments) or None,
            managers[_stable(p.property_id, len(managers))],
        ]
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=row_no, column=col, value=value)
            if isinstance(value, date):
                cell.number_format = "DD-MMM-YY" if not us else "MM/DD/YYYY"
        colour = "risk" if distressed or status == "Vacating" else "good" if status == "Renewed" else \
            "watch" if status in ("Negotiating", "Holdover") else None
        if colour and _stable(lz0.lease_id + "fill", 10) < 7:  # people colour most rows, not all
            for col in range(1, len(headers) + 1):
                ws.cell(row=row_no, column=col).fill = PatternFill("solid", fgColor=FILLS[colour])
        row_no += 1
        serial += 1
        written += 1
        if mess.on(0.05):
            row_no += 1  # someone left an empty row
            mess.counts["blank_row"] += 1

    notes = wb.create_sheet("Notes")
    notes["A1"] = "Colour code: red = at risk, green = renewed, yellow = in discussion"
    notes["A2"] = "Rents exclude CAM and taxes unless noted"
    notes["A3"] = "Send renewal notices at least one notice period before expiry"
    lists = wb.create_sheet("Lists")
    for i, s in enumerate(["Not started", "Notice sent", "Negotiating", "LOI signed", "Legal review", "Renewed",
                           "Vacating", "Holdover"], start=1):
        lists.cell(row=i, column=1, value=s)
    out.xlsx(SOURCE, TABLE, "Lease_Renewal_Tracker", wb, written)
    return {"rows": written, "stale_rows": len(stale_rows)}


def _rent_cell(mess: Mess, value: float, market):
    if mess.on(0.2):
        mess.counts["formatted_number"] += 1
        return mess.choice([_short_rent(value, market), f"{market.currency_marks[0]}{format_number(value, market, 0)}",
                            format_number(value, market, 0)])
    return round(value, 2)


def _date_cell(mess: Mess, d: date | None, market, p: float):
    if d is None:
        return None
    if mess.on(p):
        mess.counts["date_as_text"] += 1
        if mess.on(0.1):
            return mess.choice(["TBC", "TBD", "check lease"])
        return mess.choice([d.strftime("%d-%b-%y"), d.strftime("%B %Y"), d.strftime("%d.%m.%Y"),
                            d.strftime(market.local_date_fmt), f"{_ordinal(d.day)} {d:%b %Y}"])
    return d


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _yes_no(mess: Mess, value: bool):
    if value:
        return mess.variant("Yes", ("Y", "yes - email", "Sent", "YES"), 0.3)
    return mess.variant("No", ("N", "", "Pending", "no"), 0.3) or None
