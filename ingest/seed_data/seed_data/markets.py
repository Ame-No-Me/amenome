"""Market profiles: the local facts that make the fake landlord look real.

India (default) uses rupees, rent per sq ft per month, GST and Indian date
formats. The US profile uses dollars, rent per sq ft per year and no tax on rent.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class City:
    name: str
    state: str
    pin_prefix: str
    code: str
    localities: tuple[str, ...]
    aliases: tuple[str, ...]  # spellings other systems use for the same city
    rent_factor: float = 1.0
    industrial: bool = False
    state_code: str = ""  # GST state code (India only)


@dataclass(frozen=True)
class Market:
    key: str
    faker_locale: str
    currency: str
    currency_marks: tuple[str, ...]  # how people write the currency by hand
    cities: tuple[City, ...]
    rent_per: str  # "month" or "year": the basis of the rent rates below
    rent_rates: dict[str, tuple[float, float]]  # unit type -> rate per sq ft
    cam_rates: dict[str, tuple[float, float]]  # unit type -> service charge per sq ft
    tax_name: str | None
    tax_rate: float
    deposit_months: dict[str, tuple[int, int]]  # property type -> months of rent
    escalations: tuple[tuple[float, int, float], ...]  # (percent, every n months, weight)
    lease_terms: dict[str, tuple[int, ...]]  # property type -> term options in months
    lock_in_months: tuple[int, ...]
    notice_months: tuple[int, ...]
    due_days: tuple[int, ...]
    payment_methods: tuple[tuple[str, float], ...]
    local_date_fmt: str  # how this market writes dates by hand
    indian_grouping: bool  # 1,25,000 instead of 125,000
    fy_start_month: int
    tz_offset_minutes: int
    company_suffixes: tuple[tuple[str, tuple[str, ...]], ...]  # canonical, variants
    rent_round: int  # round rents to this many decimals (negative = tens)
    late_fee_pct: float  # of the overdue invoice
    voucher_types: dict[str, str]  # business kind -> old accounting system label
    landlord: str
    landlord_spvs: tuple[str, ...]


INDIA = Market(
    key="in",
    faker_locale="en_IN",
    currency="INR",
    currency_marks=("₹", "Rs.", "Rs ", "INR "),
    cities=(
        City("Bengaluru", "Karnataka", "560", "BLR",
             ("Outer Ring Road", "Whitefield", "Electronic City", "Hebbal", "Koramangala", "MG Road"),
             ("Bangalore", "BANGALORE", "Blr", "bengaluru", "Bangalore Urban"), 1.0, False, "29"),
        City("Mumbai", "Maharashtra", "400", "BOM",
             ("Bandra Kurla Complex", "Andheri East", "Lower Parel", "Powai", "Malad West"),
             ("Bombay", "MUMBAI", "mumbai", "Mumbai Suburban"), 1.5, False, "27"),
        City("Pune", "Maharashtra", "411", "PNQ",
             ("Hinjewadi", "Kharadi", "Viman Nagar", "Baner"),
             ("PUNE", "Poona", "pune"), 0.85, False, "27"),
        City("Hyderabad", "Telangana", "500", "HYD",
             ("HITEC City", "Gachibowli", "Madhapur", "Financial District"),
             ("HYDERABAD", "Hyd", "hyderabad"), 0.85, False, "36"),
        City("Chennai", "Tamil Nadu", "600", "MAA",
             ("OMR", "Guindy", "Taramani", "Anna Salai"),
             ("Madras", "CHENNAI", "chennai"), 0.8, False, "33"),
        City("Gurugram", "Haryana", "122", "GGN",
             ("Cyber City", "Golf Course Road", "Sohna Road", "Udyog Vihar"),
             ("Gurgaon", "GURGAON", "gurgaon", "Gurugram (Gurgaon)"), 1.05, False, "06"),
        City("Bhiwandi", "Maharashtra", "421", "BHW",
             ("Mankoli", "Vadpe", "Pimplas"),
             ("BHIWANDI", "Bhiwandi-Nizampur", "Bhiwandi, Thane"), 1.0, True, "27"),
        City("Chakan", "Maharashtra", "410", "CHK",
             ("Chakan MIDC Phase II", "Mahalunge", "Nighoje"),
             ("CHAKAN", "Chakan MIDC", "Chakan, Pune"), 1.0, True, "27"),
        City("Hoskote", "Karnataka", "562", "HSK",
             ("Hoskote Industrial Area", "Soukya Road"),
             ("HOSKOTE", "Hosakote"), 1.0, True, "29"),
    ),
    rent_per="month",
    rent_rates={
        "office": (70, 130), "retail_inline": (150, 300), "retail_anchor": (60, 100),
        "kiosk": (220, 420), "warehouse": (20, 32), "storage": (25, 40),
    },
    cam_rates={
        "office": (12, 22), "retail_inline": (20, 35), "retail_anchor": (14, 22),
        "kiosk": (20, 35), "warehouse": (2, 4), "storage": (5, 9),
    },
    tax_name="GST",
    tax_rate=0.18,
    deposit_months={"office": (6, 10), "retail": (3, 6), "industrial": (3, 6), "mixed_use": (4, 8)},
    escalations=((15.0, 36, 0.6), (5.0, 12, 0.4)),
    lease_terms={"office": (36, 60, 108), "retail": (36, 60, 108), "industrial": (60, 108, 120),
                 "mixed_use": (36, 60, 108)},
    lock_in_months=(12, 24, 36),
    notice_months=(3, 6),
    due_days=(1, 5, 7, 7, 10),
    payment_methods=(("NEFT", 0.45), ("RTGS", 0.3), ("Cheque", 0.12), ("IMPS", 0.08), ("UPI", 0.05)),
    local_date_fmt="%d/%m/%Y",
    indian_grouping=True,
    fy_start_month=4,
    tz_offset_minutes=330,
    company_suffixes=(
        ("Private Limited", ("Pvt Ltd", "Pvt. Ltd.", "PVT LTD", "Private Ltd", "P Ltd")),
        ("Limited", ("Ltd", "Ltd.", "LTD")),
        ("LLP", ("L.L.P.", "llp")),
    ),
    rent_round=-1,
    late_fee_pct=1.5,
    voucher_types={"INVOICE": "Sales", "PAYMENT": "Receipt", "LATE_FEE": "Debit Note",
                   "CREDIT_NOTE": "Credit Note", "DEPOSIT": "Receipt", "DEPOSIT_REFUND": "Payment",
                   "REVERSAL": "Journal", "DEPOSIT_ADJUSTMENT": "Journal"},
    landlord="Saptaparni Commercial Estates",
    landlord_spvs=("Saptaparni Office Parks Pvt Ltd", "Saptaparni Retail Assets Pvt Ltd",
                   "SCE Logistics Parks Pvt Ltd", "Saptaparni Mixed Use Holdings LLP"),
)

US = Market(
    key="us",
    faker_locale="en_US",
    currency="USD",
    currency_marks=("$", "USD ", "US$"),
    cities=(
        City("Austin", "TX", "787", "AUS", ("The Domain", "Downtown", "East Riverside", "South Congress"),
             ("AUSTIN", "austin", "Austin TX"), 1.15),
        City("Dallas", "TX", "752", "DAL", ("Uptown", "Deep Ellum", "Preston Center"),
             ("DALLAS", "dallas", "Dallas TX"), 1.0),
        City("Chicago", "IL", "606", "CHI", ("The Loop", "River North", "Fulton Market", "West Loop"),
             ("CHICAGO", "Chi", "chicago"), 1.1),
        City("Atlanta", "GA", "303", "ATL", ("Midtown", "Buckhead", "Perimeter Center"),
             ("ATLANTA", "Atl", "atlanta"), 0.95),
        City("Denver", "CO", "802", "DEN", ("LoDo", "Cherry Creek", "RiNo"),
             ("DENVER", "denver"), 1.0),
        City("Boston", "MA", "021", "BOS", ("Back Bay", "Seaport", "Financial District"),
             ("BOSTON", "boston", "Boston MA"), 1.4),
        City("Edison", "NJ", "088", "EDI", ("Raritan Center", "Edison Industrial Park"),
             ("EDISON", "Edison Twp"), 1.2, True),
        City("Joliet", "IL", "604", "JOL", ("Arsenal Road", "Laraway Road"),
             ("JOLIET", "joliet"), 1.0, True),
        City("Phoenix", "AZ", "850", "PHX", ("Southwest Valley", "Sky Harbor Center"),
             ("PHOENIX", "Phx", "phoenix"), 0.9, True),
    ),
    rent_per="year",
    rent_rates={
        "office": (28, 60), "retail_inline": (22, 45), "retail_anchor": (12, 22),
        "kiosk": (40, 80), "warehouse": (6, 11), "storage": (8, 14),
    },
    cam_rates={
        "office": (9, 16), "retail_inline": (6, 12), "retail_anchor": (4, 8),
        "kiosk": (6, 12), "warehouse": (2, 4), "storage": (3, 5),
    },
    tax_name=None,
    tax_rate=0.0,
    deposit_months={"office": (1, 3), "retail": (1, 3), "industrial": (1, 2), "mixed_use": (1, 3)},
    escalations=((3.0, 12, 0.7), (2.5, 12, 0.15), (4.0, 12, 0.15)),
    lease_terms={"office": (36, 60, 84, 120), "retail": (60, 84, 120), "industrial": (60, 84, 120),
                 "mixed_use": (36, 60, 84)},
    lock_in_months=(),
    notice_months=(6, 9, 12),
    due_days=(1, 1, 5),
    payment_methods=(("ACH", 0.6), ("Check", 0.2), ("Wire", 0.2)),
    local_date_fmt="%m/%d/%Y",
    indian_grouping=False,
    fy_start_month=1,
    tz_offset_minutes=-360,
    company_suffixes=(
        ("Inc.", ("Inc", "INC", "Incorporated")),
        ("LLC", ("L.L.C.", "llc", "Llc")),
        ("Corp.", ("Corp", "Corporation", "CORP")),
    ),
    rent_round=2,
    late_fee_pct=5.0,
    voucher_types={"INVOICE": "Invoice", "PAYMENT": "Payment", "LATE_FEE": "Charge",
                   "CREDIT_NOTE": "Credit Memo", "DEPOSIT": "Payment", "DEPOSIT_REFUND": "Refund",
                   "REVERSAL": "Journal Entry", "DEPOSIT_ADJUSTMENT": "Journal Entry"},
    landlord="Kestrel Bay Properties",
    landlord_spvs=("Kestrel Bay Office I LLC", "Kestrel Bay Retail LLC", "KBP Industrial Fund LLC",
                   "Kestrel Bay Mixed Use LP"),
)

MARKETS = {"in": INDIA, "us": US}


def format_number(value: float, market: Market, decimals: int = 2) -> str:
    """Format with thousands separators, the way a person or Excel would show it."""
    text = f"{abs(value):,.{decimals}f}"
    if market.indian_grouping:
        whole, _, frac = text.replace(",", "").partition(".")
        if len(whole) > 3:
            head, tail = whole[:-3], whole[-3:]
            groups = []
            while len(head) > 2:
                groups.insert(0, head[-2:])
                head = head[:-2]
            if head:
                groups.insert(0, head)
            whole = ",".join(groups + [tail])
        text = whole + ("." + frac if frac else "")
    return ("-" if value < 0 else "") + text
