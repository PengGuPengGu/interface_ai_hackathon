"""Extract, select, and compare qualified financial values from one crawl."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from html import unescape
import re
from urllib.parse import urlsplit

from contract import Answer, Conflict, Page, Source


PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
MONEY = re.compile(r"\$\s*([-+]?\d[\d,]*(?:\.\d+)?)\s*([km])?\b", re.I)
TERM = re.compile(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten|twelve)\s*[- ]?\s*(months?|years?)\b", re.I)
NUMBERS = {word: i for i, word in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}
DATE_TEXT = r"(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2}(?:\d{2})?|[A-Za-z]+\.?\s+\d{1,2},?\s+\d{4})"
EFFECTIVE = re.compile(r"\beffective\s*(?:(?:as of|on|from)\s*)?" + DATE_TEXT, re.I)
EXPIRES = re.compile(r"\b(?:ends?|ended|expires?|expired|valid through|valid until)\s*(?:on\s*)?" + DATE_TEXT, re.I)
LOANS = {"mortgage", "auto", "personal", "recreational", "heloc", "home_equity", "home_improvement"}
DEPOSITS = {"certificate", "checking", "savings"}


def clean(text: str) -> str:
    text = unescape(text).replace("–", "-").replace("—", "-").replace("’", "'")
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    return re.sub(r"\s+", " ", re.sub(r"[*_`#]", "", text)).strip()


def published_date(pattern, text):
    match = pattern.search(text)
    if match:
        raw = match[1].replace(",", "").replace(".", "")
        for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%B %d %Y", "%b %d %Y"):
            try:
                return datetime.strptime(raw, fmt).date()
            except ValueError:
                pass
    return None


def term_months(text):
    match = TERM.search(text)
    if match:
        number = int(match[1]) if match[1].isdigit() else NUMBERS[match[1].lower()]
        return number * (12 if match[2].lower().startswith("year") else 1)
    return None


def amounts(text):
    values = []
    previous_end = 0
    for match in MONEY.finditer(text):
        number = Decimal(match[1].replace(",", "")) * {"k": 1000, "m": 1000000}.get((match[2] or "").lower(), 1)
        range_separator = values and re.fullmatch(r"\s*(?:[-–—]|to)\s*", text[previous_end:match.start()])
        if not range_separator and re.search(r"(?:\b(?:negative|minus)\s*|[-−]\s*)$", text[:match.start()], re.I):
            number = -abs(number)
        values.append(number)
        previous_end = match.end()
    return values


def bounds(text):
    interval = re.search(r"\$\s*(\d[\d,]*(?:\.\d+)?)\s*(?:-|to)\s*\$?\s*(\d[\d,]*(?:\.\d+)?)", text)
    if interval:
        return tuple(Decimal(value.replace(",", "")) for value in interval.groups())
    values = amounts(text)
    if not values:
        return None, None
    if len(values) >= 2:
        return values[0], values[1]
    if re.search(r"\b(?:or less|up to|maximum)\b", text, re.I):
        return Decimal(0), values[0]
    return values[0], None


def model_years(text):
    match = re.search(r"\b((?:19|20)\d{2})\s*-\s*((?:19|20)?\d{2})\b", text)
    if match:
        lo = int(match[1])
        hi = int(match[2]) if len(match[2]) == 4 else lo // 100 * 100 + int(match[2])
        return min(lo, hi), max(lo, hi)
    match = re.search(r"\b((?:19|20)\d{2})\b", text)
    if match:
        year = int(match[1])
        return (None, year) if "older" in text.lower() else (year, year)
    return None, None


def family(text):
    text = text.lower()
    patterns = (
        ("card", r"\b(?:visa|credit cards?)\b"),
        ("certificate", r"\b(?:certificates?|cds?|iras?)\b"),
        ("heloc", r"\bheloc\b|home equity line"),
        ("home_improvement", r"home improvement"),
        ("home_equity", r"home equity"),
        ("mortgage", r"mortgage|home loans?|construction loan"),
        ("recreational", r"\b(?:boats?|rvs?|atvs?|snowmobile|jet ski|recreational)\b"),
        ("auto", r"\b(?:auto|car|vehicle|motorcycle)\b|model year"),
        ("personal", r"personal loan|signature loan"),
        ("checking", r"\bchecking\b"),
        ("savings", r"\b(?:savings|money market|hsa)\b"),
    )
    return next((name for name, pattern in patterns if re.search(pattern, text)), "")


def metric(header):
    header = header.lower()
    if "apy" in header or "yield" in header:
        return "apy"
    if "apr" in header or "annual percentage rate" in header:
        return "apr"
    if "rate" in header:
        return "rate"
    return ""


def authority(fact):
    path = urlsplit(fact.url).path.lower().rstrip("/")
    if re.search(r"/(?:newsroom|learn|blog|calculators?|promo)(?:/|$)", path):
        return 1
    owner = {
        "auto": ("/auto-loans", "/auto-motorcycle-loans"),
        "mortgage": ("/home-loans", "/mortgage-rates"),
        "card": ("/credit-cards",), "personal": ("/personal-loans",),
    }
    if any(path.endswith(suffix) for suffix in owner.get(fact.family, ())):
        return 6
    if path in {"/rates", "/business-rates"}:
        return 6 if fact.family in DEPOSITS else 5
    return 4


@dataclass(frozen=True)
class Rate:
    family: str
    product: str
    metric: str
    value: tuple[Decimal, ...]
    term: int | None
    balance: tuple[Decimal | None, Decimal | None]
    years: tuple[int | None, int | None]
    tags: frozenset[str]
    effective: date | None
    expires: date | None
    url: str
    quote: str

    def key(self):
        return self.family, self.product, self.metric, self.term, self.balance, self.years, self.tags

    def active(self, on):
        return (self.effective is None or self.effective <= on) and (self.expires is None or on <= self.expires)

    def source(self, sid):
        return Source(self.url, sid, self.quote)

    def render(self):
        label = self.product
        if self.term:
            label = f"{self.term}-month {label}"
        qualifiers = [tag for tag in ("business", "jumbo", "special", "roth", "traditional", "intro") if tag in self.tags and tag not in label.lower()]
        if qualifiers:
            label += " (" + ", ".join(qualifiers) + ")"
        lo, hi = self.balance
        if lo is not None or hi is not None:
            amount = f"${lo:,.2f}" if lo is not None else "$0"
            label += f" [{amount}" + (f" to ${hi:,.2f}]" if hi is not None else " and up]")
        if self.years != (None, None):
            label += f" [model years {self.years[0] or 'earlier'}-{self.years[1] or 'later'}]"
        values = "–".join(f"{value:f}%" for value in self.value)
        return f"{label}: {values} {self.metric.upper()}."


def cells(line):
    return [clean(cell) for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def tables(markdown):
    lines = markdown.splitlines()
    index = 0
    while index + 1 < len(lines):
        if not (lines[index].lstrip().startswith("|") and re.fullmatch(r"[\s|:-]+", lines[index + 1])):
            index += 1
            continue
        headers = cells(lines[index])
        start = index
        index += 2
        rows = []
        while index < len(lines) and lines[index].lstrip().startswith("|"):
            row = cells(lines[index])
            if len(row) == len(headers):
                rows.append((row, lines[index].strip()))
            index += 1
        before = []
        for raw in reversed(lines[max(0, start - 35):start]):
            text = clean(raw).lstrip("- ")
            if raw.lstrip().startswith("|") or len(text) > 110 or text.endswith("."):
                break
            if text:
                before.append(text)
            if len(before) == 4:
                break
        after = []
        for raw in lines[index:index + 24]:
            text = clean(raw)
            if raw.lstrip().startswith(("|", "#", "[", "- [")):
                break
            if text:
                after.append(text)
            if len(after) == 5:
                break
        yield headers, rows, " ".join(reversed(before)), "\n".join(after)


def extract(page):
    path = urlsplit(page.url).path.lower()
    for headers, rows, heading, notes in tables(page.markdown):
        low_headers = [header.lower() for header in headers]
        if not any(metric(header) for header in headers):
            continue
        effective = published_date(EFFECTIVE, notes)
        expires = published_date(EXPIRES, notes)
        for row, quote in rows:
            label = row[0]
            context = clean(f"{heading} {label}").lower()
            kind = family(label) or family(heading)
            if "model year" in label.lower() and family(heading) == "recreational":
                kind = "recreational"
            if "points" in low_headers:
                kind = "mortgage"
            if not kind and any("apy" in h or "yield" in h for h in low_headers):
                kind = "certificate" if term_months(label) else "savings"
            if not kind:
                continue
            tags = {tag for tag in ("business", "jumbo", "special", "roth", "traditional", "intro") if re.search(rf"\b{tag}", context)}
            if path.startswith("/business"):
                tags.add("business")
            if kind == "mortgage":
                tags.add("refinance" if "refinance" in context else "purchase")
                tags.update(tag for tag in ("fixed", "conventional", "arm", "fha", "va", "usda", "construction") if re.search(rf"\b{tag}\b", context))
            if kind == "certificate":
                product = "Certificate"
            elif kind == "card":
                match = re.search(r"(?:business\s+)?(?:platinum|rewards)\s+visa", context)
                if not match:
                    continue
                product = match[0].title()
                if "introductory" in context or "balance transfer" in label.lower():
                    tags.add("intro")
            elif kind in LOANS:
                product = {"auto": "Auto Loan", "mortgage": "Mortgage", "personal": "Personal Loan"}.get(kind, heading or kind.replace("_", " "))
                if kind == "recreational":
                    product = "Boat and RV Loan" if re.search(r"\b(?:boat|rv)\b", heading, re.I) else "Powersport Loan"
            else:
                product = label if not label.startswith("$") else heading
                product = re.sub(r"^business\s+", "", product, flags=re.I).strip()
                product = re.sub(r"^(?:checking|savings) accounts?\s+", "", product, flags=re.I)
            scope = " ".join(cell for head, cell in zip(low_headers, row) if not metric(head) and not any(word in head for word in ("payment", "points", "min.")))
            term = term_months(scope)
            years = model_years(scope) if "model year" in scope.lower() else (None, None)
            balance = bounds(scope) if kind not in {"certificate", "card", "auto"} else (None, None)
            for header, value in zip(headers[1:], row[1:]):
                measure = metric(header)
                values = tuple(Decimal(number) for number in PERCENT.findall(value))
                if measure and values and len(values) <= 2:
                    if measure == "rate" and kind not in DEPOSITS | {"mortgage"}:
                        measure = "apr"
                    yield Rate(kind, product, measure, values, term, balance, years, frozenset(tags), effective, expires, page.url, quote)
    # Small crawls and copied excerpts sometimes publish labeled rates without a table.
    for line in page.markdown.splitlines():
        match = re.match(r"(.+?)\s+(APY|APR|dividend rate)\s*:?\s*(\d+(?:\.\d+)?)\s*%", clean(line), re.I)
        if match:
            kind = family(match[1])
            if kind:
                tags = frozenset(tag for tag in ("business", "jumbo", "special", "roth", "traditional") if tag in match[1].lower())
                product = "Certificate" if kind == "certificate" else match[1]
                yield Rate(kind, product, metric(match[2]), (Decimal(match[3]),), term_months(match[1]), (None, None), (None, None), tags,
                           published_date(EFFECTIVE, line), published_date(EXPIRES, line), page.url, line.strip())


def contains(bounds_, value):
    lo, hi = bounds_
    return (lo is None or lo <= value) and (hi is None or value <= hi)


def overlap(left, right):
    lower = max((value for value in (left[0], right[0]) if value is not None), default=None)
    upper = min((value for value in (left[1], right[1]) if value is not None), default=None)
    return None if lower is not None and upper is not None and lower > upper else (lower, upper)


def choose(records):
    rank = lambda fact: (authority(fact), fact.effective or date.min)
    best = max(map(rank, records))
    top = [fact for fact in records if rank(fact) == best]
    if len({fact.value for fact in top}) > 1:
        return None
    return min(top, key=lambda fact: (fact.url, fact.quote))


class RateIndex:
    def __init__(self, pages: list[Page]):
        self.rates = tuple(dict.fromkeys(fact for page in pages for fact in extract(page)))

    def answer(self, question: str, on: date, snapshot_id: str) -> Answer | None:
        q = clean(question).lower()
        if re.search(r"\b(?:url|link|website|where (?:can|do) i (?:find|see))\b", q):
            return None
        kind = family(q)
        if not kind or not re.search(r"\b(?:rates?|aprs?|apys?|interest|dividend|yield)\b", q):
            return None
        decline = Answer("I can't confirm a published rate for that product and tier.", confident=False)
        if kind not in DEPOSITS and re.search(r"\b(?:best|top)\b", q):
            return Answer("Please ask for the lowest or highest published rate; the best loan also depends on its terms and your eligibility.", confident=False)
        if len({term_months(match[0]) for match in TERM.finditer(q)}) > 1:
            return decline
        if re.search(r"\b(?:fees?|credit score|fico|cltv|loan[- ]to[- ]value|qualif\w*|eligib\w*)\b", q):
            return decline
        if re.search(r"\b(?:arm|adjustable|construction|fha|usda|va)\b", q):
            return decline
        term = term_months(q)
        year = re.search(r"\b(?:19|20)\d{2}\b", q) if kind in {"auto", "recreational"} else None
        money = amounts(q)
        if any(value < 0 for value in money):
            return decline
        requested = {tag for tag in ("business", "jumbo", "special", "roth", "traditional", "intro") if re.search(rf"\b{tag}", q)}
        if "commercial" in q:
            requested.add("business")
        if re.search(r"\b(?:non[- ]intro\w*|after (?:the )?intro\w*)\b", q):
            requested.discard("intro")
        if re.search(r"\b(?:non[- ]jumbo|regular|standard)\b", q):
            requested.discard("jumbo")
        if re.search(r"\bnon[- ]special\b", q):
            requested.discard("special")
        if re.search(r"\b(?:standard|non[- ]intro\w*)\b", q):
            requested.discard("intro")
        if "apy" in q or "yield" in q:
            measures = {"apy"}
        elif "apr" in q:
            measures = {"apr"}
        elif "dividend" in q:
            measures = {"rate"}
        else:
            measures = {"apy"} if kind in DEPOSITS else {"rate", "apr"} if kind == "mortgage" else {"apr"}
        if "dividend" in q and ("apy" in q or "yield" in q):
            measures.add("rate")
        matches = [fact for fact in self.rates if fact.family == kind and fact.metric in measures and fact.active(on)]
        if kind != "card" or "business" in q or "personal" in q or re.search(r"\b(?:platinum|rewards)\b", q):
            matches = [fact for fact in matches if ("business" in requested) == ("business" in fact.tags)]
        if term is not None:
            matches = [fact for fact in matches if fact.term == term]
        if year:
            matches = [fact for fact in matches if fact.years != (None, None) and contains(fact.years, int(year[0]))]
        if money and kind not in {"certificate", "card", "auto"}:
            matches = [fact for fact in matches if fact.balance != (None, None) and all(contains(fact.balance, value) for value in money)]
        if kind == "certificate":
            matches = [fact for fact in matches if requested <= fact.tags and bool(requested & {"roth", "traditional"}) == bool(fact.tags & {"roth", "traditional"})]
            if term and "jumbo" not in requested:
                matches = [fact for fact in matches if "jumbo" not in fact.tags]
            if re.search(r"\b(?:regular|standard|non[- ]special)\b", q):
                matches = [fact for fact in matches if "special" not in fact.tags]
        if kind in {"savings", "checking", "card"}:
            names = {fact.product for fact in matches}
            named = [name for name in names if name.lower() in q or re.sub(r"\s+visa$", "", name.lower()) in q]
            if named:
                matches = [fact for fact in matches if fact.product in named]
            elif kind == "savings" and "money market" not in q and re.search(r"\bsavings tiers?\b", q):
                matches = [fact for fact in matches if fact.product.lower() == "share savings"]
            if kind == "card":
                matches = [fact for fact in matches if ("intro" in fact.tags) == ("intro" in requested)]
        if kind == "recreational":
            if re.search(r"\b(?:boats?|rvs?)\b", q):
                matches = [fact for fact in matches if fact.product == "Boat and RV Loan"]
            elif re.search(r"\b(?:atvs?|snowmobiles?|jet skis?|powersports?)\b", q):
                matches = [fact for fact in matches if fact.product == "Powersport Loan"]
        if kind == "mortgage":
            purpose = "refinance" if "refinanc" in q else "purchase"
            matches = [fact for fact in matches if purpose in fact.tags and not fact.tags & {"arm", "fha", "va", "usda", "construction"}]
            if not money and term is None:
                ceilings = [fact.balance[1] for fact in matches if fact.balance[1] is not None]
                if ceilings:
                    matches = [fact for fact in matches if fact.balance[1] == min(ceilings)]
            elif money:
                ceilings = [fact.balance[1] for fact in matches if fact.balance[1] is not None]
                if ceilings:
                    matches = [fact for fact in matches if fact.balance[1] == min(ceilings)]
        groups = {}
        for fact in matches:
            key = list(fact.key())
            if year:
                key[5] = (None, None)
            if money and kind not in {"certificate", "card", "auto"}:
                key[4] = (None, None)
            groups.setdefault(tuple(key), []).append(fact)
        selected = [choose(group) for group in groups.values()]
        if not selected or any(fact is None for fact in selected):
            return decline
        lowest = bool(re.search(r"\blowest\b", q))
        highest = bool(re.search(r"\b(?:highest|maximum|best|top)\b", q))
        if lowest and highest:
            return decline
        if lowest:
            selected = [min(selected, key=lambda fact: min(fact.value))]
        elif highest:
            selected = [max(selected, key=lambda fact: max(fact.value))]
        target = re.search(r"(\d+(?:\.\d+)?)\s*%", q)
        lead = ""
        if target:
            exact = [fact for fact in selected if Decimal(target[1]) in fact.value]
            if not exact:
                if lowest or highest:
                    adjective = "lowest" if lowest else "highest"
                    lead = f"That is not the {adjective} published rate. "
                else:
                    lead = "That rate is not listed. "
            selected = exact or [max(selected, key=lambda fact: max(fact.value))]
        selected.sort(key=lambda fact: (fact.term or 0, fact.product, fact.metric, str(fact.balance), sorted(fact.tags)))
        evidence = list(selected)
        for fact in selected:
            agreeing = [other for other in matches if other.key() == fact.key() and other.value == fact.value]
            evidence.extend(sorted(agreeing, key=authority, reverse=True)[:3])
        sources = list({(fact.url, fact.quote): fact.source(snapshot_id) for fact in evidence}.values())
        note = "The cited schedule takes precedence over a conflicting source." if any(
            other.value != fact.value for fact in selected for other in matches
            if other.product == fact.product and other.metric == fact.metric and other.term == fact.term
        ) else None
        return Answer(lead + "\n".join(fact.render() for fact in selected), sources, conflict_note=note)

    def conflicts(self, on: date, snapshot_id: str) -> list[Conflict]:
        groups = {}
        for fact in self.rates:
            tags = fact.tags
            if fact.expires and fact.expires < on:
                tags -= {"special", "intro"}
            if fact.effective is None or fact.effective <= on:
                groups.setdefault((*fact.key()[:4], tags), []).append(fact)
        regions = {}
        for key, records in groups.items():
            for index, left in enumerate(records):
                for right in records[index + 1:]:
                    if left.value == right.value:
                        continue
                    if ((left.balance == (None, None)) != (right.balance == (None, None))
                            or (left.years == (None, None)) != (right.years == (None, None))):
                        continue
                    balance, years = overlap(left.balance, right.balance), overlap(left.years, right.years)
                    if balance is not None and years is not None:
                        regions.setdefault((key, balance, years), set()).update((left, right))
        reports = []
        for (_, balance, years), records in sorted(regions.items(), key=lambda item: repr(item[0])):
            group = sorted(records, key=lambda fact: (fact.url, fact.quote))
            values = {fact.value for fact in group}
            active = [fact for fact in group if fact.active(on)]
            if not active:
                continue
            winner = choose(active)
            evidence = list({(fact.url, fact.quote): fact.source(snapshot_id) for fact in group}.values())
            rendered = ["–".join(f"{value:f}%" for value in numbers) for numbers in sorted(values)]
            resolution = "–".join(f"{value:f}%" for value in winner.value) if winner else None
            reason = "Preferred the authoritative schedule, then its latest applicable effective date." if winner else "Equally authoritative sources disagree."
            scope = replace(group[0], balance=balance, years=years)
            reports.append(Conflict(scope.render().split(":")[0] + " " + scope.metric.upper(), rendered, evidence, resolution, reason))
        return reports
