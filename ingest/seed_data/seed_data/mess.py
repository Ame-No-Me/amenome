"""Controlled messiness: the errors real exports are full of.

Level 0 adds no random errors (the sources still differ from each other in IDs,
formats and column names, like real systems do). Level 1 is a realistic amount
of mess and level 2 is heavy. Row-level problems (duplicates, broken references,
impossible values) are logged so tests can check that cleaning catches them.
"""

from __future__ import annotations

import random
from collections import Counter
from datetime import date

from .markets import Market, format_number

LEVELS = {0: 0.0, 1: 1.0, 2: 2.5}
DATE_ALTERNATIVES = ("%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%d-%b-%Y", "%d %B %Y", "%Y/%m/%d", "%Y%m%d", "%d.%m.%Y")


class Mess:
    def __init__(self, level: int, seed: int, market: Market):
        if level not in LEVELS:
            raise ValueError("mess level must be 0, 1 or 2")
        self.level = level
        self.k = LEVELS[level]
        self.rng = random.Random(f"mess-{seed}-{level}")
        self.market = market
        self.issues: list[dict] = []  # answer key for row-level problems
        self.counts: Counter = Counter()  # cell-level problems, counted only

    # -- basics

    def on(self, p: float) -> bool:
        return self.k > 0 and self.rng.random() < min(1.0, p * self.k)

    def log(self, source: str, table: str, key: str, issue: str, detail: str = "") -> None:
        self.issues.append({"source": source, "table": table, "record_key": key, "issue": issue, "detail": detail})

    def choice(self, options):
        return self.rng.choice(options)

    # -- cell level

    def blank(self, value, p: float, tokens: tuple = ("",)):
        if self.on(p):
            self.counts["missing_value"] += 1
            return self.rng.choice(tokens)
        return value

    def spaces(self, text: str, p: float = 0.02) -> str:
        if text and self.on(p):
            self.counts["stray_whitespace"] += 1
            return self.rng.choice([" " + text, text + " ", text + "  ", " " + text + " "])
        return text

    def recase(self, text: str, p: float = 0.05) -> str:
        if text and self.on(p):
            self.counts["inconsistent_case"] += 1
            return self.rng.choice([text.upper(), text.lower(), text.title()])
        return text

    def typo(self, text: str, p: float = 0.01, force: bool = False) -> str:
        if len(text) > 4 and (force or self.on(p)):
            self.counts["typo"] += 1
            i = self.rng.randint(1, len(text) - 3)
            if text[i].isalpha() and text[i + 1].isalpha():
                return text[:i] + text[i + 1] + text[i] + text[i + 2:]
            return text[:i] + text[i + 1:]
        return text

    def variant(self, canonical: str, variants: tuple[str, ...], p: float) -> str:
        if variants and self.on(p):
            self.counts["label_variant"] += 1
            return self.rng.choice(variants)
        return canonical

    def date_text(self, d: date | None, fmt: str, p: float = 0.06) -> str:
        if d is None:
            return ""
        if self.on(p):
            self.counts["mixed_date_format"] += 1
            fmt = self.rng.choice([f for f in DATE_ALTERNATIVES if f != fmt])
        return d.strftime(fmt)

    def money_text(self, value: float | None, p: float = 0.15, decimals: int = 2) -> str:
        if value is None:
            return ""
        if not self.on(p):
            return f"{value:.{decimals}f}"
        self.counts["formatted_number"] += 1
        style = self.rng.random()
        grouped = format_number(value, self.market, decimals if self.rng.random() < 0.5 else 0)
        if style < 0.55:
            return grouped
        mark = self.rng.choice(self.market.currency_marks)
        return f"{mark}{grouped}" if style < 0.9 else f"{grouped} {self.market.currency}"

    def number_text(self, value: int | float | None, p: float = 0.1) -> str:
        if value is None:
            return ""
        if self.on(p):
            self.counts["formatted_number"] += 1
            return format_number(value, self.market, 0)
        return str(value)

    def phone_text(self, e164: str, p: float = 0.5) -> str:
        """People type phone numbers in many ways."""
        if not self.on(p):
            return e164
        self.counts["phone_format"] += 1
        if self.market.key == "in":
            n = e164[3:]
            return self.rng.choice([n, "0" + n, f"+91 {n[:5]} {n[5:]}", f"+91-{n}", f"91{n}", f"{n[:5]}-{n[5:]}"])
        n = e164[2:]
        return self.rng.choice([f"({n[:3]}) {n[3:6]}-{n[6:]}", f"{n[:3]}-{n[3:6]}-{n[6:]}", n, f"1{n}",
                                f"{n[:3]}.{n[3:6]}.{n[6:]}"])

    def email_text(self, email: str, p: float = 0.03) -> str:
        if not self.on(p):
            return email
        self.counts["bad_email"] += 1
        return self.rng.choice([email.upper(), email.replace("@", ""), email + ";", " " + email,
                                email.replace(".example", ".exmaple"), email.split("@")[0]])

    def name_variant(self, base: str, suffix: str, p: float, force: bool = False) -> str:
        """Same company, written the way another person or system would."""
        name = f"{base} {suffix}"
        if not (force or self.on(p)):
            return name
        self.counts["name_variant"] += 1
        variants = dict(self.market.company_suffixes).get(suffix, ())
        style = self.rng.random()
        if style < 0.4 and variants:
            return f"{base} {self.rng.choice(variants)}"
        if style < 0.6:
            return name.upper()
        if style < 0.75 and "&" in base:
            return f"{base.replace('&', 'and')} {suffix}"
        if style < 0.85 and self.market.key == "in":
            return f"M/s {name}"
        if style < 0.93:
            return base
        return name.replace(" ", "  ", 1)
