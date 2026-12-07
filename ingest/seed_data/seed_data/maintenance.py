"""Source 3: the maintenance app's API, saved as JSON pages once a month.

Each monthly dump holds every ticket that was created or changed that month,
so one ticket can appear in several dumps with different statuses. The app
changed its API version partway through: older dumps use epoch-millisecond
timestamps and a "vendor" field, newer ones use ISO timestamps, nested cost
and "assigned_vendor".
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

from .mess import Mess
from .output import Output
from .world import World, WorkOrder, add_months, iter_months, month_end

SOURCE = "maintenance"
PAGE_SIZE = 100
PRIORITY_V2 = {1: "Critical", 2: "High", 3: "Medium", 4: "Low"}
SHOUTY = ("pls check urgent!!", "ASAP", "still not fixed!!!", "pls do the needful", "very urgent")


def _slug(category: str) -> str:
    return category.lower().replace(" & ", "_and_").replace("/", "_").replace(" ", "_")


def _ms(dt: datetime | None) -> int | None:
    return int(dt.timestamp() * 1000) if dt else None


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") if dt else None


def write(world: World, mess: Mess, out: Output) -> dict:
    drift = add_months(world.window_start, 10)
    orders = world.work_orders
    bad_times = set()
    for o in orders:
        if o.resolved_at and mess.on(0.004):
            bad_times.add(o.wo_id)
            mess.log(SOURCE, "work_orders", o.number, "impossible_value", "resolved before it was created")
    site_names = {}
    for p in world.properties:
        name = p.name
        if mess.on(0.15):
            name = mess.choice([f"{p.name} - Tower A", p.name.upper(), mess.typo(p.name, 0, force=True),
                                p.name.replace(" ", "")])
            mess.counts["site_name_variant"] += 1
        site_names[p.property_id] = name

    changes: dict[int, list[datetime]] = {}
    for o in orders:
        changes[o.wo_id] = [t for t in (o.created_at, o.first_response_at, o.on_hold_from, o.resolved_at,
                                        o.closed_at, o.cancelled_at) if t]
    pages = 0
    for month in iter_months(world.window_start, world.as_of - timedelta(days=1)):
        start = datetime.combine(month, time(0, 0), world.tz)
        cutoff = min(datetime.combine(month_end(month), time(23, 59, 59), world.tz), world.now)
        batch = [o for o in orders if o.created_at <= cutoff and any(start <= t <= cutoff for t in changes[o.wo_id])]
        v2 = month >= drift
        records = []
        for o in batch:
            rec = _record_v2(world, mess, o, cutoff, site_names, o.wo_id in bad_times) if v2 else \
                _record_v1(world, mess, o, cutoff, site_names, o.wo_id in bad_times)
            records.append(rec)
            if mess.on(0.006):
                records.append(rec)
                mess.log(SOURCE, "work_orders", o.number, "duplicate_row", f"listed twice in the {month:%Y-%m} dump")
        total = len(records)
        chunks = [records[i:i + PAGE_SIZE] for i in range(0, total, PAGE_SIZE)] or [[]]
        for n, chunk in enumerate(chunks, start=1):
            if v2:
                payload = {"data": chunk,
                           "meta": {"page": n, "per_page": PAGE_SIZE, "total": total,
                                    "next_page": n + 1 if n < len(chunks) else None},
                           "exported_at": _iso(cutoff)}
            else:
                payload = {"page": n, "page_size": PAGE_SIZE, "total_count": total, "results": chunk}
            out.json(SOURCE, "work_orders", f"work_orders_{month:%Y-%m}_page_{n:03d}", payload, len(chunk))
            pages += 1
    return {"api_change_month": drift.isoformat(), "pages": pages}


def _description(mess: Mess, text: str) -> str:
    if mess.on(0.05):
        mess.counts["free_text_noise"] += 1
        return mess.choice([text.upper() + "!!!", f"{text} {mess.choice(SHOUTY)}", text.lower().replace("not", "nt")])
    return mess.typo(text, 0.03)


def _location(mess: Mess, o: WorkOrder) -> str | None:
    if not o.unit:
        return None
    u = o.unit.unit_number
    return mess.variant(u, (f"Unit {u}", f"{u}, Floor {o.unit.floor}", f"#{u}", f"Shop {u}"), 0.2)


def _resolved(o: WorkOrder, cutoff: datetime, bad: bool) -> datetime | None:
    if not o.resolved_at or o.resolved_at > cutoff:
        return None
    return o.created_at - timedelta(hours=3) if bad else o.resolved_at


def _record_v1(world: World, mess: Mess, o: WorkOrder, cutoff: datetime, site_names: dict, bad: bool) -> dict:
    comments = [{"ts": _ms(t), "by": who, "text": text} for t, who, text in o.comments if t <= cutoff]
    cost = None
    if o.cost is not None and o.resolved_at and o.resolved_at <= cutoff:
        cost = o.cost
        if mess.on(0.03):
            cost = f"{o.cost:,.0f}"
            mess.counts["formatted_number"] += 1
    return {
        "id": o.wo_id,
        "ticket_no": o.number,
        "site": {"id": o.prop.site_id, "name": site_names[o.prop.property_id]},
        "location": _location(mess, o) or "Common Area",
        "category": mess.recase(o.category, 0.05),
        "priority": mess.blank(f"P{o.priority}", 0.02, (None, "")),
        "status": o.status_at(cutoff),
        "title": _description(mess, o.description),
        "raised_by": {"name": o.reporter_name, "email": mess.blank(o.reporter_email, 0.05, (None, ""))},
        "created_at": _ms(o.created_at),
        "updated_at": _ms(o.last_change_before(cutoff)),
        "resolved_at": _ms(_resolved(o, cutoff, bad)),
        "vendor": {"id": o.vendor[0], "name": o.vendor[1]} if o.vendor and o.first_response_at <= cutoff else None,
        "cost": cost,
        "comments": comments,
        "rating": o.rating if o.closed_at and o.closed_at <= cutoff else None,
    }


def _record_v2(world: World, mess: Mess, o: WorkOrder, cutoff: datetime, site_names: dict, bad: bool) -> dict:
    end = o.resolved_at if o.resolved_at and o.resolved_at <= cutoff else cutoff
    sla = WorkOrder.SLA_HOURS[o.priority]
    status = o.status_at(cutoff)
    rec = {
        "id": o.wo_id,
        "number": o.number,
        "site_id": o.prop.site_id,
        "site_name": site_names[o.prop.property_id],
        "unit": _location(mess, o),
        "category": _slug(o.category),
        "priority": mess.blank(PRIORITY_V2[o.priority], 0.02, (None,)),
        "status": status.upper() if status else None,
        "summary": _description(mess, o.description),
        "reported_by": {"name": o.reporter_name, "email": mess.blank(o.reporter_email, 0.05, (None, ""))},
        "created_at": _iso(o.created_at),
        "updated_at": _iso(o.last_change_before(cutoff)),
        "resolved_at": _iso(_resolved(o, cutoff, bad)),
        "closed_at": _iso(o.closed_at if o.closed_at and o.closed_at <= cutoff else None),
        "assigned_vendor": {"vendor_id": o.vendor[0], "vendor_name": o.vendor[1]}
        if o.vendor and o.first_response_at <= cutoff else None,
        "cost": {"amount": o.cost, "currency": world.market.currency}
        if o.cost is not None and o.resolved_at and o.resolved_at <= cutoff else None,
        "sla": {"target_hours": sla, "breached": (end - o.created_at).total_seconds() > sla * 3600},
        "comments": [{"created_at": _iso(t), "author": who, "body": text}
                     for t, who, text in o.comments if t <= cutoff],
        "satisfaction": o.rating if o.closed_at and o.closed_at <= cutoff else None,
        "photos": [f"https://files.fixit-app.example/wo/{o.wo_id}/{i}.jpg" for i in range(o.wo_id % 3)],
    }
    if mess.on(0.02):
        del rec["photos"]  # field missing entirely, not just empty
        mess.counts["missing_field"] += 1
    return rec
