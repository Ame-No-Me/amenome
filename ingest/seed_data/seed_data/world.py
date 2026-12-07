"""The clean "true" world of one fake commercial landlord.

Everything here is consistent: every lease points to a real unit and tenant,
rents follow the escalation rules, and the ledger adds up. The source-system
writers (pms.py, accounting.py, ...) then export this world the way real
systems would, each with its own IDs and formats, and mess.py adds the errors.
Keeping the clean world separate gives us an answer key for testing cleaning.
"""

from __future__ import annotations

import calendar
import math
import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

from faker import Faker

from .markets import City, Market

# ---------------------------------------------------------------- date helpers


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def month_start(d: date) -> date:
    return d.replace(day=1)


def month_end(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def months_between(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + (b.month - a.month)


def iter_months(first: date, last: date):
    m = month_start(first)
    while m <= last:
        yield m
        m = add_months(m, 1)


def fiscal_year(d: date, fy_start_month: int) -> str:
    """'2025-26' style fiscal year label (India), or '2025' when FY = calendar year."""
    if fy_start_month == 1:
        return str(d.year)
    start = d.year if d.month >= fy_start_month else d.year - 1
    return f"{start}-{str(start + 1)[-2:]}"


# ---------------------------------------------------------------- the entities


@dataclass
class Property:
    property_id: str
    code: str
    name: str
    ptype: str  # office | retail | industrial | mixed_use
    city: City
    locality: str
    address: str
    pincode: str
    year_built: int
    acquired_on: date
    owner_entity: str
    manager_name: str
    manager_email: str
    status: str
    site_id: int  # the maintenance app's own number for this building
    quality: float
    units: list[Unit] = field(default_factory=list)

    @property
    def leasable_area(self) -> int:
        return sum(u.area for u in self.units)


@dataclass
class Unit:
    unit_id: int
    prop: Property
    unit_number: str
    floor: str
    utype: str  # office | retail_inline | retail_anchor | kiosk | warehouse | storage
    area: int

    @property
    def group(self) -> str:
        return {"retail_inline": "retail", "retail_anchor": "retail", "kiosk": "retail"}.get(self.utype, self.utype)


@dataclass
class Tenant:
    tenant_id: str
    customer_code: str  # the accounting system's own ID for the same company
    legal_name: str
    base_name: str
    suffix: str
    trading_name: str
    industry: str
    group: str  # which kind of space they rent
    tax_id: str | None
    contact_name: str
    contact_email: str
    contact_phone: str
    credit_rating: str
    behaviour: str  # reliable | late | partial | distressed (hidden truth)
    payment_method: str
    created_on: date
    distress_from: date | None = None


@dataclass
class Lease:
    seq: int
    unit: Unit
    tenant: Tenant
    start: date
    end: date  # contractual end date
    status: str  # Active | Expired | Terminated | Holdover | Pending
    signed_on: date
    base_rent: float  # monthly rent in the first year
    cam_monthly: float
    escalation_pct: float
    escalation_every: int
    deposit: float
    lock_in_months: int | None
    notice_months: int
    renewal_option: bool
    due_day: int
    terminated_on: date | None = None

    @property
    def lease_id(self) -> str:
        return f"L-{self.seq:06d}"

    @property
    def contract_ref(self) -> str:
        """How the accounting system refers to the same lease."""
        return f"LSE/{self.start.year}/{self.seq:04d}"

    def rent_on(self, d: date, rent_round: int) -> float:
        steps = max(0, months_between(self.start, d)) // self.escalation_every
        return round(self.base_rent * (1 + self.escalation_pct / 100) ** steps, rent_round)

    def billing_end(self, as_of: date) -> date:
        """Last day the tenant is billed for."""
        if self.status == "Holdover":
            return as_of
        if self.terminated_on:
            return self.terminated_on
        return self.end


@dataclass
class LedgerEntry:
    posted_on: date
    tenant: Tenant
    lease: Lease | None  # None = payment the accounts team never matched to a lease
    kind: str  # INVOICE | PAYMENT | LATE_FEE | CREDIT_NOTE | DEPOSIT | DEPOSIT_REFUND | REVERSAL
    amount: float  # always positive; kind decides debit or credit
    rent: float = 0.0
    cam: float = 0.0
    tax: float = 0.0
    period: date | None = None
    method: str | None = None
    reference: str | None = None
    note: str = ""
    entry_no: int = 0

    DEBIT_KINDS = ("INVOICE", "LATE_FEE", "DEPOSIT_REFUND", "REVERSAL")

    @property
    def is_debit(self) -> bool:
        return self.kind in self.DEBIT_KINDS


@dataclass
class WorkOrder:
    wo_id: int
    number: str
    prop: Property
    unit: Unit | None
    tenant: Tenant | None
    category: str
    priority: int  # 1 = critical ... 4 = low
    description: str
    reporter_name: str
    reporter_email: str
    created_at: datetime
    first_response_at: datetime | None
    on_hold_from: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None
    cancelled_at: datetime | None
    vendor: tuple[str, str] | None
    cost: float | None
    rating: int | None
    comments: list[tuple[datetime, str, str]]

    SLA_HOURS = {1: 4, 2: 24, 3: 72, 4: 168}

    def status_at(self, t: datetime) -> str | None:
        if t < self.created_at:
            return None
        if self.cancelled_at and self.cancelled_at <= t:
            return "cancelled"
        if self.closed_at and self.closed_at <= t:
            return "closed"
        if self.resolved_at and self.resolved_at <= t:
            return "resolved"
        if self.on_hold_from and self.on_hold_from <= t:
            return "on_hold"
        if self.first_response_at and self.first_response_at <= t:
            return "in_progress"
        return "open"

    def last_change_before(self, t: datetime) -> datetime:
        times = [x for x in (self.created_at, self.first_response_at, self.on_hold_from, self.resolved_at,
                             self.closed_at, self.cancelled_at) if x and x <= t]
        return max(times)


@dataclass
class World:
    market: Market
    as_of: date
    window_start: date
    tz: timezone
    properties: list[Property]
    units: list[Unit]
    tenants: list[Tenant]
    leases: list[Lease]
    ledger: list[LedgerEntry]
    work_orders: list[WorkOrder]

    @property
    def now(self) -> datetime:
        """End of the day before as_of: the moment the exports were taken."""
        return datetime.combine(self.as_of, time(0, 0), self.tz) - timedelta(seconds=1)


# ---------------------------------------------------------------- name parts

TYPE_CODES = {"office": "OFF", "retail": "RTL", "industrial": "IND", "mixed_use": "MXU"}
NAME_PREFIXES = ("Aurora", "Sapphire", "Banyan", "Crescent", "Horizon", "Lotus", "Orion", "Summit", "Vertex",
                 "Zenith", "Cedar", "Monsoon", "Indigo", "Tamarind", "Sandalwood", "Harbour", "Granite",
                 "Meridian", "Silverline", "Kingfisher", "Riverstone", "Northgate", "Palmgrove", "Skyline")
NAME_SUFFIXES = {
    "office": ("Tech Park", "Business Centre", "Corporate Tower", "IT Park", "Trade Centre", "Business Bay"),
    "retail": ("Mall", "Square", "Arcade", "Galleria", "Plaza", "Central"),
    "industrial": ("Logistics Park", "Industrial Estate", "Warehousing Hub", "Distribution Park"),
    "mixed_use": ("One", "Commons", "Towers", "Junction", "District"),
}
INDUSTRIES = {
    "office": (("IT Services", ("Infotech", "Technologies", "Software", "Digital", "Systems")),
               ("Financial Services", ("Finserv", "Capital", "Securities", "Wealth Advisors")),
               ("Consulting", ("Consulting", "Advisory", "Associates")),
               ("Pharma", ("Pharma", "Lifesciences", "Healthcare")),
               ("Co-working", ("Workspaces", "Cowork", "Spaces")),
               ("Legal", ("Legal", "Law Partners"))),
    "retail": (("Apparel", ("Fashions", "Apparels", "Clothing")),
               ("Food & Beverage", ("Foods", "Cafe", "Kitchens", "Hospitality")),
               ("Electronics", ("Electronics", "Gadgets", "Digital World")),
               ("Jewellery", ("Jewellers", "Gems")),
               ("Supermarket", ("Retail", "Hypermarket", "Mart")),
               ("Entertainment", ("Cinemas", "Entertainment", "Gaming")),
               ("Personal Care", ("Salon", "Wellness", "Cosmetics"))),
    "warehouse": (("Logistics", ("Logistics", "Supply Chain", "Freight", "Warehousing")),
                  ("E-commerce", ("Commerce", "Fulfilment", "Online Retail")),
                  ("FMCG Distribution", ("Consumer Products", "Distributors", "Agencies")),
                  ("Auto Components", ("Auto Components", "Engineering", "Precision Parts"))),
    "storage": (("Records Storage", ("Records", "Archives", "Storage")),),
}
BRAND_START = ("Zen", "Nu", "Ver", "Aur", "Qui", "Lum", "Sol", "Tri", "Ori", "Kai", "Vel", "Ara", "Ny", "Ev",
               "Om", "Pra", "Ish", "Tav", "Rua", "Bel")
BRAND_END = ("trix", "vora", "nex", "ora", "via", "lytics", "stra", "nova", "mint", "bay", "loop", "kart",
             "verse", "wise", "dyne", "lio", "ster", "zo")
WO_CATEGORIES = {
    "office": (("HVAC", 25), ("Electrical", 18), ("Plumbing", 15), ("Lift", 8), ("Housekeeping", 12),
               ("Security", 5), ("IT/Network", 7), ("Civil", 6), ("Pest Control", 4)),
    "retail": (("HVAC", 20), ("Electrical", 18), ("Plumbing", 14), ("Lift", 6), ("Housekeeping", 14),
               ("Security", 8), ("Signage", 6), ("Fire Safety", 6), ("Civil", 5), ("Pest Control", 3)),
    "industrial": (("Dock & Shutter", 22), ("Electrical", 20), ("Civil", 18), ("Fire Safety", 14),
                   ("Security", 12), ("Plumbing", 8), ("Pest Control", 6)),
}
WO_TEXT = {
    "HVAC": ("AC not cooling in {area}", "Strange noise from AHU on floor {floor}", "Too hot in {area} since morning",
             "Water dripping from AC duct in {area}", "Thermostat not responding in {area}"),
    "Electrical": ("Lights flickering in {area}", "Power socket not working in {area}",
                   "Tripping issue on floor {floor}", "UPS alarm beeping near {area}", "Tube lights fused in {area}"),
    "Plumbing": ("Water leakage near {area}", "Washroom tap broken on floor {floor}", "Drain blocked in {area}",
                 "Low water pressure in washrooms", "Flush not working in gents washroom"),
    "Lift": ("Lift {n} stuck between floors", "Lift {n} door not closing properly", "Lift {n} making grinding noise"),
    "Housekeeping": ("Garbage not cleared from {area}", "Carpet stain in {area} needs cleaning",
                     "Washrooms not cleaned since morning", "Pantry area very dirty"),
    "Security": ("Access card not working for new employee", "Unknown person loitering near {area}",
                 "CCTV camera {n} not recording", "Parking boom barrier stuck"),
    "IT/Network": ("Building Wi-Fi down on floor {floor}", "Fibre cable damaged in riser", "Intercom not working"),
    "Civil": ("Ceiling tile broken in {area}", "Crack in wall near {area}", "Roof leaking during rain",
              "Floor tile loose in {area}", "Door hinge broken in {area}"),
    "Pest Control": ("Cockroaches seen in {area}", "Rodent problem near {area}", "Mosquito fogging needed"),
    "Signage": ("Shop signage light not working", "Mall directory board damaged", "Signage approval pending"),
    "Fire Safety": ("Fire alarm false trigger on floor {floor}", "Fire extinguisher expired near {area}",
                    "Sprinkler leaking in {area}", "Smoke detector beeping"),
    "Dock & Shutter": ("Rolling shutter {n} stuck half open", "Dock leveller {n} not working",
                       "Dock door {n} damaged by truck"),
}
WO_AREAS = ("conference room", "pantry", "reception", "server room", "cabin 4", "work bay B", "store room",
            "lobby", "parking level 1", "loading bay", "staircase", "corridor")
VENDORS = {
    "HVAC": ("CoolBreeze HVAC Services", "Arctic Air Engineers"), "Electrical": ("BrightSpark Electricals",),
    "Plumbing": ("FlowFix Plumbing",), "Lift": ("LiftCare Elevators",), "Housekeeping": ("CleanPro Facility Services",),
    "Security": ("ShieldGuard Security",), "IT/Network": ("NetLink Infra",), "Civil": ("SolidBuild Contractors",),
    "Pest Control": ("PestAway Solutions",), "Signage": ("SignCraft Studio",), "Fire Safety": ("FireSafe Systems",),
    "Dock & Shutter": ("DockMaster Equipment",),
}


# surnames of famous business families, kept out of fake company names to avoid confusion
FAMOUS_SURNAMES = {"tata", "ambani", "birla", "adani", "mahindra", "bajaj", "godrej", "mittal", "premji", "nadar",
                   "kirloskar", "wadia", "jindal", "goenka", "piramal", "hinduja", "munjal", "singhania", "dalmia",
                   "poonawalla", "walton", "bezos", "musk", "gates", "buffett", "dell", "trump"}


def _poisson(rng: random.Random, lam: float) -> int:
    if lam <= 0:
        return 0
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def _pick(rng: random.Random, weighted):
    items, weights = zip(*weighted)
    return rng.choices(items, weights=weights)[0]


def _slug(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())[:20] or "company"


# ---------------------------------------------------------------- the builder


class WorldBuilder:
    def __init__(self, market: Market, seed: int, scale: float, as_of: date, months: int = 24):
        self.m = market
        self.rng = random.Random(f"world-{seed}")
        self.fake = Faker(market.faker_locale)
        self.fake.seed_instance(seed)
        self.scale = scale
        self.as_of = as_of
        self.window_start = add_months(month_start(as_of), -months)
        self.tz = timezone(timedelta(minutes=market.tz_offset_minutes))
        self.tenants: list[Tenant] = []
        self.tenants_by_group: dict[str, list[Tenant]] = {}
        self._used_names: set[str] = set()

    # -- properties and units

    def build_properties(self) -> list[Property]:
        rng, m = self.rng, self.m
        n = max(4, round(24 * self.scale))
        types = ["office", "retail", "industrial", "mixed_use"]
        types += rng.choices(types, weights=[40, 25, 20, 15], k=n - 4)
        rng.shuffle(types)
        metros = [c for c in m.cities if not c.industrial]
        hubs = [c for c in m.cities if c.industrial]
        names: set[str] = set()
        counters: dict[str, int] = {}
        props = []
        for i, ptype in enumerate(types, start=1):
            city = rng.choice(hubs if ptype == "industrial" else metros)
            while True:
                name = f"{rng.choice(NAME_PREFIXES)} {rng.choice(NAME_SUFFIXES[ptype])}"
                if name not in names:
                    names.add(name)
                    break
            key = f"{city.code}-{TYPE_CODES[ptype]}"
            counters[key] = counters.get(key, 0) + 1
            locality = rng.choice(city.localities)
            pincode = city.pin_prefix + f"{rng.randint(1, 99):03d}"
            manager = self.fake.name()
            built = rng.randint(1996, 2021)
            acquired = date(rng.randint(max(2009, built), 2023), rng.randint(1, 12), rng.randint(1, 28))
            props.append(Property(
                property_id=f"P{i:03d}",
                code=f"{key}-{counters[key]:02d}",
                name=name,
                ptype=ptype,
                city=city,
                locality=locality,
                address=f"{rng.randint(1, 250)}, {locality}",
                pincode=pincode,
                year_built=built,
                acquired_on=acquired,
                owner_entity=m.landlord_spvs[["office", "retail", "industrial", "mixed_use"].index(ptype)],
                manager_name=manager,
                manager_email=f"{_slug(manager.split()[0])}.{_slug(manager.split()[-1])}@{_slug(m.landlord)}.example",
                status="Under Renovation" if rng.random() < 0.06 else "Active",
                site_id=100 + i * 7 + rng.randint(0, 6),
                quality=rng.uniform(0.85, 1.2),
            ))
        return props

    def build_units(self, props: list[Property]) -> list[Unit]:
        rng, us = self.rng, self.m.key == "us"
        units: list[Unit] = []
        next_id = 10001

        def add(prop: Property, number: str, floor: str, utype: str, area: int) -> None:
            nonlocal next_id
            unit = Unit(next_id, prop, number, floor, utype, int(round(area, -1)))
            next_id += rng.randint(1, 3)  # gaps, like a real database after deletes
            prop.units.append(unit)
            units.append(unit)

        def office_area() -> int:
            band = rng.choices([(1200, 3500), (3500, 12000), (12000, 32000)], weights=[35, 45, 20])[0]
            return rng.randint(*band)

        def floor_label(f: int) -> str:
            if f == 0:
                return "1" if us else "G"
            return str(f + 1) if us else str(f)

        for p in props:
            if p.ptype in ("office", "mixed_use"):
                floors = rng.randint(4, 14)
                target = rng.randint(10, 30) if p.ptype == "office" else rng.randint(8, 18)
                f = 1 if p.ptype == "mixed_use" else 0
                while len(p.units) < target and f <= floors:
                    for k in range(1, rng.randint(1, 3) + 1):
                        label = floor_label(f)
                        add(p, f"{label}{k:02d}", label, "office", office_area())
                    f += 1
                if p.ptype == "mixed_use":
                    for k in range(1, rng.randint(6, 10)):
                        add(p, f"{'1' if us else 'G'}-{k:02d}", "1" if us else "G", "retail_inline",
                            rng.randint(350, 2500))
                for k in range(1, rng.randint(0, 4) + 1):
                    add(p, f"B1-S{k}", "B1", "storage", rng.randint(150, 800))
            elif p.ptype == "retail":
                floors = ["LG", "G", "1", "2", "3"] if not us else ["L1", "L2", "L3"]
                for k in range(1, rng.randint(1, 3) + 1):
                    add(p, f"A-{k}", rng.choice(floors[:2]), "retail_anchor", rng.randint(15000, 60000))
                for k in range(1, rng.randint(20, 45) + 1):
                    fl = rng.choice(floors)
                    add(p, f"{fl}-{k:02d}", fl, "retail_inline", rng.randint(350, 3000))
                for k in range(1, rng.randint(3, 8) + 1):
                    add(p, f"K-{k:02d}", rng.choice(floors), "kiosk", rng.randint(80, 250))
            else:  # industrial
                for k in range(1, rng.randint(3, 8) + 1):
                    add(p, f"WH-{k:02d}", "G" if not us else "1", "warehouse", rng.randint(25000, 200000))
        return units

    # -- tenants

    def _surname(self) -> str:
        while True:
            name = self.fake.last_name()
            if name.lower() not in FAMOUS_SURNAMES:
                return name

    def _company_name(self, group: str) -> tuple[str, str, str, str]:
        rng = self.rng
        industry, words = rng.choice(INDUSTRIES[group])
        word = rng.choice(words)
        suffix = _pick(rng, [(s[0], w) for s, w in zip(self.m.company_suffixes, (55, 30, 15))])
        while True:
            style = rng.random()
            if style < 0.5:
                base = f"{self._surname()} {word}"
                brand = base
            elif style < 0.85:
                brand = rng.choice(BRAND_START) + rng.choice(BRAND_END)
                base = f"{brand} {word}"
            else:
                base = f"{self._surname()} & {self._surname()} {word}"
                brand = base
            if base not in self._used_names:
                self._used_names.add(base)
                break
        if group == "retail" and rng.random() < 0.6:
            trading = f"{brand} {rng.choice(words)}" if style >= 0.5 else brand
        else:
            trading = brand
        return base, suffix, trading, industry

    def _tax_id(self, state_code: str) -> str:
        rng = self.rng
        if self.m.key == "us":
            return f"{rng.randint(10, 99)}-{rng.randint(1000000, 9999999)}"
        letters = "ABCDEFGHJKLMNPQRSTUVWXYZ"
        pan = "".join(rng.choice(letters) for _ in range(3)) + "C" + rng.choice(letters)
        pan += f"{rng.randint(1000, 9999)}" + rng.choice(letters)
        check = rng.choice("0123456789ABCDEFGHJKLMNPQRSTUVWXYZ")
        return f"{state_code or '27'}{pan}1Z{check}"

    def _phone(self) -> str:
        rng = self.rng
        if self.m.key == "us":
            # 555-01XX numbers are reserved for fiction, so no real person gets texted by a demo
            return f"+1{rng.randint(201, 989)}55501{rng.randint(0, 99):02d}"
        return f"+91{rng.choice('6789')}{rng.randint(100000000, 999999999)}"

    def new_tenant(self, group: str, city: City, since: date) -> Tenant:
        rng, fake = self.rng, self.fake
        base, suffix, trading, industry = self._company_name(group)
        rating = _pick(rng, [("A", 40), ("B", 35), ("C", 18), ("D", 7)])
        weights = {"A": (85, 10, 4, 1), "B": (72, 18, 7, 3), "C": (50, 25, 15, 10), "D": (30, 30, 20, 20)}[rating]
        behaviour = _pick(rng, list(zip(("reliable", "late", "partial", "distressed"), weights)))
        first, last = fake.first_name(), fake.last_name()
        n = len(self.tenants) + 1
        t = Tenant(
            tenant_id=f"T{n:05d}",
            customer_code=f"CU{(n * 37) % 90000 + 10000:05d}",
            legal_name=f"{base} {suffix}",
            base_name=base,
            suffix=suffix,
            trading_name=trading,
            industry=industry,
            group=group,
            tax_id=self._tax_id(city.state_code) if rng.random() < 0.93 else None,
            contact_name=f"{first} {last}",
            contact_email=f"{_slug(first)}.{_slug(last)}@{_slug(base)}.example",
            contact_phone=self._phone(),
            credit_rating=rating,
            behaviour=behaviour,
            payment_method=_pick(rng, self.m.payment_methods),
            created_on=since - timedelta(days=rng.randint(10, 90)),
        )
        if behaviour == "distressed":
            last_month = add_months(month_start(self.as_of), -1)
            t.distress_from = add_months(last_month, -rng.randint(3, 12))
        self.tenants.append(t)
        self.tenants_by_group.setdefault(group, []).append(t)
        return t

    def tenant_for(self, unit: Unit, since: date) -> Tenant:
        rng = self.rng
        pool = self.tenants_by_group.get(unit.group, [])
        if pool and rng.random() < 0.15:
            same_building = [t for t in pool if any(lz.unit.prop is unit.prop for lz in self._leases_of(t))]
            if same_building and rng.random() < 0.6:
                return rng.choice(same_building)
            return rng.choice(pool)
        return self.new_tenant(unit.group, unit.prop.city, since)

    def _leases_of(self, tenant: Tenant) -> list[Lease]:
        return self._by_tenant.get(tenant.tenant_id, [])

    # -- leases

    def _make_lease(self, unit: Unit, start: date, term: int, status: str, tenant: Tenant | None = None) -> Lease:
        rng, m = self.rng, self.m
        tenant = tenant or self.tenant_for(unit, start)
        lo, hi = m.rent_rates[unit.utype]
        rate = rng.uniform(lo, hi) * unit.prop.city.rent_factor * unit.prop.quality
        # rents signed years ago were lower: roughly 4% a year of market growth
        rate *= (1 - 0.04) ** max(0, (self.as_of - start).days / 365)
        divisor = 12 if m.rent_per == "year" else 1
        rent = round(unit.area * rate / divisor, m.rent_round)
        clo, chi = m.cam_rates[unit.utype]
        cam = round(unit.area * rng.uniform(clo, chi) / divisor, m.rent_round)
        pct, every, _ = _pick(rng, [(e, e[2]) for e in m.escalations])
        dlo, dhi = m.deposit_months[unit.prop.ptype]
        lease = Lease(
            seq=0,
            unit=unit,
            tenant=tenant,
            start=start,
            end=add_months(start, term) - timedelta(days=1),
            status=status,
            signed_on=start - timedelta(days=rng.randint(15, 120)),
            base_rent=rent,
            cam_monthly=cam,
            escalation_pct=pct,
            escalation_every=every,
            deposit=round(rent * rng.randint(dlo, dhi), m.rent_round),
            lock_in_months=rng.choice(m.lock_in_months) if m.lock_in_months else None,
            notice_months=rng.choice(m.notice_months),
            renewal_option=rng.random() < 0.55,
            due_day=rng.choice(m.due_days),
        )
        self._by_tenant.setdefault(tenant.tenant_id, []).append(lease)
        return lease

    def build_leases(self, units: list[Unit]) -> list[Lease]:
        rng, as_of = self.rng, self.as_of
        self._by_tenant: dict[str, list[Lease]] = {}
        leases: list[Lease] = []
        occupancy = {"office": 0.86, "retail_inline": 0.9, "retail_anchor": 0.95, "kiosk": 0.8,
                     "warehouse": 0.92, "storage": 0.6}
        for unit in units:
            terms = self.m.lease_terms[unit.prop.ptype]
            opened = date(unit.prop.year_built, 7, 1)  # no lease can start before the building opened
            occupied = rng.random() < occupancy[unit.utype]
            current = None
            if occupied:
                term = rng.choice(terms)
                if rng.random() < 0.04:  # lease ran out, tenant still there and paying
                    end = as_of - timedelta(days=rng.randint(20, 240))
                    start = add_months(end + timedelta(days=1), -term)
                    current = self._make_lease(unit, start, term, "Holdover")
                else:
                    months_in = rng.randint(1, max(1, min(term - 1, months_between(opened, as_of))))
                    start = month_start(add_months(as_of, -months_in))
                    if rng.random() < 0.3:
                        start += timedelta(days=rng.randint(1, 20))
                    current = self._make_lease(unit, start, term, "Active")
                leases.append(current)
            elif rng.random() < 0.15:  # vacant today, new lease already signed
                start = month_start(add_months(as_of, rng.randint(1, 3)))
                leases.append(self._make_lease(unit, start, rng.choice(terms), "Pending"))

            # the previous tenant of this unit
            if (occupied and rng.random() < 0.5) or (not occupied and rng.random() < 0.75):
                if current:
                    prev_end = current.start - timedelta(days=rng.randint(30, 180))
                else:
                    prev_end = as_of - timedelta(days=rng.randint(60, 700))
                term = rng.choice(terms)
                start = add_months(prev_end + timedelta(days=1), -term)
                if start < opened:
                    continue
                prev = self._make_lease(unit, start, term, "Expired")
                if rng.random() < 0.18:  # tenant left early
                    prev.status = "Terminated"
                    prev.terminated_on = prev_end
                    prev.end = add_months(prev_end, rng.randint(6, 30))
                else:
                    prev.end = prev_end
                leases.append(prev)

        leases.sort(key=lambda lz: (lz.signed_on, lz.unit.unit_id))
        for i, lease in enumerate(leases, start=1):
            lease.seq = i
        return leases

    # -- money

    def build_ledger(self, leases: list[Lease]) -> list[LedgerEntry]:
        rng, m, as_of = self.rng, self.m, self.as_of
        entries: list[LedgerEntry] = []

        def jitter(d: date, lo: int, hi: int) -> date:
            return d + timedelta(days=rng.randint(lo, hi))

        def reference(method: str) -> str:
            if method in ("Cheque", "Check"):
                return f"{rng.randint(100000, 999999)}"
            if method == "UPI":
                return f"{rng.randint(10**11, 10**12 - 1)}"
            if method in ("ACH", "Wire"):
                return f"TRN{rng.randint(10**9, 10**10 - 1)}"
            return f"UTR{rng.randint(10**11, 10**12 - 1)}"

        for lease in leases:
            t = lease.tenant
            first = max(lease.start, self.window_start)
            last = min(lease.billing_end(as_of), as_of - timedelta(days=1))
            if lease.status != "Pending" and self.window_start <= lease.start < as_of:
                entries.append(LedgerEntry(jitter(lease.start, -20, 0), t, lease, "DEPOSIT", lease.deposit,
                                           method=t.payment_method, reference=reference(t.payment_method)))
            if first > last:
                continue
            carry = 0.0
            owed = 0.0  # running balance of this lease, used to settle dues from the deposit at exit

            def post(entry: LedgerEntry) -> None:
                nonlocal owed
                if entry.posted_on < as_of:
                    entries.append(entry)
                    owed += entry.amount if entry.is_debit else -entry.amount

            for period in iter_months(first, last):
                p_end = month_end(period)
                bill_from, bill_to = max(period, lease.start), min(p_end, lease.billing_end(as_of))
                share = ((bill_to - bill_from).days + 1) / ((p_end - period).days + 1)
                rent = round(lease.rent_on(period, m.rent_round) * share, 2)
                cam = round(lease.cam_monthly * share, 2)
                tax = round((rent + cam) * m.tax_rate, 2)
                total = round(rent + cam + tax, 2)
                post(LedgerEntry(bill_from, t, lease, "INVOICE", total, rent, cam, tax, period=period))

                due = period + timedelta(days=lease.due_day - 1)
                behaviour = t.behaviour
                if behaviour == "distressed":
                    behaviour = "stopped" if t.distress_from and period >= t.distress_from else "late"
                payments: list[tuple[date, float]] = []
                if behaviour == "reliable":
                    payments.append((jitter(due, -4, 4), total))
                elif behaviour == "late":
                    if rng.random() < 0.2:
                        carry += total  # pays two months together next time
                    else:
                        payments.append((jitter(due, 8, 40), round(total + carry, 2)))
                        carry = 0.0
                elif behaviour == "partial":
                    paid = round(total * rng.uniform(0.6, 0.95), m.rent_round)
                    payments.append((jitter(due, 0, 15), paid))
                    carry += total - paid
                    if rng.random() < 0.3:
                        payments.append((jitter(due, 16, 28), round(carry, 2)))
                        carry = 0.0
                else:  # stopped paying
                    if rng.random() < 0.25:
                        payments.append((jitter(due, 10, 40), round(total * rng.uniform(0.2, 0.5), m.rent_round)))

                for paid_on, amount in payments:
                    paid_on = max(paid_on, self.window_start)  # history starts here, so no earlier receipts
                    if paid_on >= as_of or amount <= 0:
                        continue
                    method = t.payment_method if rng.random() < 0.85 else _pick(rng, m.payment_methods)
                    unmatched = rng.random() < 0.025  # accounts team never tagged it to a lease
                    post(LedgerEntry(paid_on, t, None if unmatched else lease, "PAYMENT", amount,
                                     method=method, reference=reference(method)))
                    if method in ("Cheque", "Check") and rng.random() < 0.05:
                        bounced_on = jitter(paid_on, 2, 6)
                        cheque = entries[-1].reference
                        post(LedgerEntry(bounced_on, t, lease, "REVERSAL", amount, method=method, reference=cheque,
                                         note="cheque returned unpaid"))
                        if rng.random() < 0.8:  # most tenants pay again by bank transfer
                            again = m.payment_methods[0][0]
                            post(LedgerEntry(jitter(bounced_on, 3, 15), t, lease, "PAYMENT", amount,
                                             method=again, reference=reference(again)))
                    if paid_on > due + timedelta(days=30) and rng.random() < 0.5:
                        fee_on = due + timedelta(days=31)
                        fee = round(total * m.late_fee_pct / 100, 2)
                        post(LedgerEntry(fee_on, t, lease, "LATE_FEE", fee, period=period))
                        if rng.random() < 0.25:
                            post(LedgerEntry(jitter(fee_on, 3, 20), t, lease, "CREDIT_NOTE", fee,
                                             note="late fee waived"))

            ended = lease.terminated_on or (lease.end if lease.status in ("Expired", "Terminated") else None)
            if ended and self.window_start <= ended:
                settle_on = jitter(ended, 15, 60)
                if settle_on < as_of:
                    deposit_left = lease.deposit
                    if owed > 1:  # unpaid dues come out of the deposit first
                        adjust = round(min(owed, deposit_left), 2)
                        post(LedgerEntry(settle_on, t, lease, "DEPOSIT_ADJUSTMENT", adjust,
                                         note="deposit adjusted against dues"))
                        deposit_left -= adjust
                    kept = round(deposit_left * rng.choice([0, 0, 0, 0.1, 0.25]), m.rent_round)  # damages
                    if deposit_left - kept > 1:
                        post(LedgerEntry(settle_on, t, lease, "DEPOSIT_REFUND", round(deposit_left - kept, 2),
                                         method=t.payment_method, reference=reference(t.payment_method)))

        entries = [e for e in entries if self.window_start <= e.posted_on < as_of]
        entries.sort(key=lambda e: (e.posted_on, e.tenant.tenant_id, e.kind))
        for i, e in enumerate(entries, start=1):
            e.entry_no = i
        return entries

    # -- maintenance

    def build_work_orders(self, props: list[Property], leases: list[Lease]) -> list[WorkOrder]:
        rng, tz = self.rng, self.tz
        now = datetime.combine(self.as_of, time(0, 0), tz) - timedelta(seconds=1)
        orders: list[WorkOrder] = []
        unit_rate = {"office": 0.10, "retail_inline": 0.12, "retail_anchor": 0.25, "kiosk": 0.05,
                     "warehouse": 0.08, "storage": 0.02}
        staff = [self.fake.name() for _ in range(12)]

        def create(prop: Property, month: date, unit: Unit | None, tenant: Tenant | None, slow: bool) -> None:
            cat_key = {"mixed_use": "office"}.get(prop.ptype, prop.ptype)
            category = _pick(rng, WO_CATEGORIES[cat_key])
            priority = _pick(rng, [(1, 5), (2, 20), (3, 50), (4, 25)])
            if category == "Lift" and rng.random() < 0.5:
                priority = 1
            day = rng.randint(0, (month_end(month) - month).days)
            hour = rng.randint(9, 19) if rng.random() < 0.88 else rng.randint(0, 23)
            created = datetime.combine(month + timedelta(days=day), time(hour, rng.randint(0, 59)), tz)
            if created > now:
                return
            floor = unit.floor if unit else rng.choice(["G", "1", "2", "3"])
            text = rng.choice(WO_TEXT[category]).format(area=rng.choice(WO_AREAS), floor=floor, n=rng.randint(1, 6))
            mu = {1: 1.5, 2: 3.3, 3: 4.3, 4: 5.0}[priority]  # median hours to fix, on a log scale
            hours = rng.lognormvariate(mu + (1.2 if slow else 0), 0.8)
            response = created + timedelta(minutes=rng.randint(5, 480) * (3 if slow else 1))
            hold = None
            if rng.random() < 0.12:
                hold = response + timedelta(hours=rng.uniform(1, 24))
                hours += rng.uniform(48, 400)
            resolved = created + timedelta(hours=max(hours, (response - created).total_seconds() / 3600 + 0.5))
            if slow and rng.random() < 0.35:
                resolved = None  # never fixed
            cancelled = None
            if rng.random() < 0.05:
                cancelled, resolved, hold = response + timedelta(hours=rng.uniform(0.5, 6)), None, None
            closed = None
            if resolved and rng.random() < 0.8:
                closed = resolved + timedelta(hours=rng.uniform(2, 96))
            if unit and tenant:
                reporter, email = tenant.contact_name, tenant.contact_email
            else:
                reporter = rng.choice(staff)
                email = f"{_slug(reporter.split()[0])}.{_slug(reporter.split()[-1])}@{_slug(self.m.landlord)}.example"
            vendor = None
            if rng.random() < 0.7:
                name = rng.choice(VENDORS[category])
                vendor = (f"V{sum(map(ord, name)) % 900 + 100}", name)
            scale = 1 if self.m.key == "in" else 0.03
            cost = None
            if resolved and vendor:
                cost = round(rng.lognormvariate(8.3 if priority > 2 else 9.2, 0.9) * scale, 2)
                if rng.random() < 0.08:
                    cost = 0.0  # under warranty
            comments = [(response, rng.choice(staff), rng.choice(["Assigned to vendor", "Technician on the way",
                                                                  "Checked, parts required", "Looking into it"]))]
            if hold:
                comments.append((hold, rng.choice(staff), "On hold: waiting for spare parts"))
            if slow and rng.random() < 0.6:
                follow = created + timedelta(days=rng.randint(2, 20))
                if follow < now:
                    comments.append((follow, reporter, rng.choice(["Any update? Still not fixed.",
                                                                    "This is the third time we are raising this.",
                                                                    "Escalating to management, very disappointed."])))
            if resolved:
                comments.append((resolved, rng.choice(staff), rng.choice(["Issue fixed", "Resolved, please confirm",
                                                                          "Work completed"])))
            rating = rng.randint(1, 3) if slow else rng.randint(3, 5)
            orders.append(WorkOrder(
                wo_id=0, number="", prop=prop, unit=unit, tenant=tenant, category=category, priority=priority,
                description=text, reporter_name=reporter, reporter_email=email, created_at=created,
                first_response_at=response, on_hold_from=hold, resolved_at=resolved, closed_at=closed,
                cancelled_at=cancelled, vendor=vendor, cost=cost,
                rating=rating if closed and rng.random() < 0.6 else None,
                comments=sorted(comments),
            ))

        months = list(iter_months(self.window_start, self.as_of - timedelta(days=1)))
        for prop in props:
            lam = {"industrial": 0.6}.get(prop.ptype, 1.0)
            for month in months:
                for _ in range(_poisson(rng, lam)):
                    create(prop, month, None, None, False)
        for lease in leases:
            if lease.status == "Pending":
                continue
            t, end = lease.tenant, lease.billing_end(self.as_of)
            for month in months:
                if not (lease.start <= month_end(month) and month <= end):
                    continue
                lam = unit_rate[lease.unit.utype]
                slow = False
                if t.distress_from and add_months(t.distress_from, -6) <= month:
                    lam *= 3  # unhappy tenants raise more tickets, and they get fixed slower
                    slow = True
                for _ in range(_poisson(rng, lam)):
                    create(lease.unit.prop, month, lease.unit, t, slow)

        orders.sort(key=lambda o: o.created_at)
        for i, o in enumerate(orders, start=1):
            o.wo_id = 50000 + i
            o.number = f"WO-{o.created_at.year}-{i:06d}"
        return orders

    def build(self) -> World:
        props = self.build_properties()
        units = self.build_units(props)
        leases = self.build_leases(units)
        ledger = self.build_ledger(leases)
        work_orders = self.build_work_orders(props, leases)
        return World(self.m, self.as_of, self.window_start, self.tz, props, units, self.tenants, leases,
                     ledger, work_orders)


def build_world(market: Market, seed: int, scale: float, as_of: date) -> World:
    return WorldBuilder(market, seed, scale, as_of).build()
