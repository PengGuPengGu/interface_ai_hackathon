"""Retrieve cited prose and FAQ answers from a single website crawl."""
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import html
import re
from urllib.parse import urljoin, urlsplit

from contract import Answer, Source


LINK = re.compile(r"(?<!!)\[([^\]\n]+)\]\(([^\s)]+)\)")
WORDS = re.compile(r"[a-z0-9]+")
STOP = set("a an and are as at be can could did do does for from get give has have how i in is it me my of on or our please s tell that the their this to us was were what when where which who will with would you your dupaco".split())
MONTHS = "January February March April May June July August September October November December"
DATE = re.compile(r"\b(?:" + "|".join(MONTHS.split()) + r")\s+\d{1,2}(?:st|nd|rd|th)?,?\s+20\d{2}\b", re.I)
SERVICE = re.compile(r"^(Lobby|Drive[ -](?:up|through|thru)(?: window)?|(?:Live )?Video tellers?)(?: hours)?\s*:?$", re.I)
DAY = r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|weekdays?|weekends?)"
TIME = r"(?:noon|midnight|\d{1,2}(?::\d{2})?\s*[ap]\.?\s*m\.?)"
HOURS = re.compile(rf"{DAY}s?(?:\s*(?:[-–—]|through|to)\s*{DAY}s?)?\s*:?\s*(?:{TIME}\s*[-–—]\s*{TIME}|closed|ATM only)", re.I)
ADDRESS = re.compile(r"\b\d{1,6} [\w .'-]+,\s*[\w .'-]+,\s*[A-Z]{2}\s*,?\s*\d{5}(?:-\d{4})?\b")
PHONE = re.compile(r"\b(?:1[- .])?\d{3}[- .]\d{3}[- .]\d{4}\b")
WALLET = re.compile(r"\b(Apple|Google|Samsung)\s+Pay\b", re.I)
FEE_AMOUNT = re.compile(r"\$\s*(\d[\d,]*(?:\.\d+)?)")


def clean(text):
    text = LINK.sub(r"\1", re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text))
    return re.sub(r"[*_`#]", "", html.unescape(text)).replace("’", "'")


def words(text):
    tokens = set(WORDS.findall(text.lower())) - STOP
    return {word[:-2] if word.endswith(("ches", "shes")) else word[:-1] if word.endswith("s") and len(word) > 4 else word for word in tokens}


def sentences(text):
    return [part.strip(" \n-•") for part in re.split(r"(?<=[.!?])\s+(?=[A-Z])|\n", clean(text)) if part.strip(" \n-•")]


def parsed_date(text):
    match = DATE.search(text)
    if match:
        raw = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b|,", "", match[0])
        try:
            return datetime.strptime(raw, "%B %d %Y").date()
        except ValueError:
            pass
    return None


@dataclass(frozen=True)
class Passage:
    url: str
    title: str
    heading: str
    text: str
    published: date | None

    @property
    def context(self):
        return f"{self.title} {self.heading} {urlsplit(self.url).path}"

    @property
    def article(self):
        return bool(re.search(r"/(?:newsroom|news|press|blog|learn)/", self.url))


def cited(text, sid, evidence, confident=True):
    sources = {}
    for passage, quote in evidence:
        quote = " ".join(quote.split())
        sources[passage.url, quote] = Source(passage.url, sid, quote)
    return Answer(text, list(sources.values()), confident=confident)


class TextIndex:
    def __init__(self, pages):
        self.passages = []
        for page in pages:
            published = parsed_date("\n".join(page.markdown.splitlines()[:20]))
            heading, pending = "", []
            for paragraph in page.markdown.split("\n\n"):
                paragraph = paragraph.strip()
                plain = clean(paragraph).strip()
                if not paragraph or paragraph.startswith("!["):
                    continue
                if paragraph.startswith("#") or SERVICE.fullmatch(plain):
                    heading = plain
                    pending = []
                    continue
                inline_service = re.match(
                    rf"^(Lobby|Drive[ -](?:up|through|thru)(?: window)?|(?:Live )?Video tellers?)(?: hours)?\s*:?\s+(?={DAY})",
                    plain, re.I,
                )
                if inline_service:
                    heading = inline_service[1]
                    pending = []
                # A linked FAQ question and its following answer form one unit.
                if re.match(r"[-*]?\s*\[[^\]]+\?\]", paragraph):
                    pending = [paragraph]
                    continue
                body = "\n\n".join(pending + [paragraph])
                pending = []
                self.passages.append(Passage(page.url, page.title, heading, body, published))
        self.tokens = [(p, words(p.text), words(p.context)) for p in self.passages]

    def _rank(self, question, on):
        query = words(question)
        candidates = []
        for passage, body, context in self.tokens:
            if passage.published and passage.published > on:
                continue
            if re.search(r"handpicked|related (?:posts|articles)", passage.heading, re.I):
                continue
            matched = len(query & body)
            score = matched * 3 + len(query & context)
            if matched or query & context:
                candidates.append((score, passage))
        return [p for _, p in sorted(candidates, key=lambda row: row[0], reverse=True)[:100]]

    def _links(self, kind, passages, sid, business=False):
        options = []
        if kind == "certificate":
            visible = {passage.url for passage in passages}
            passages = [passage for passage in self.passages if passage.url in visible]
        schedules = {
            passage.url.rstrip("/"): passage for passage in passages
            if "%" in passage.text and re.search(r"\|\s*(?:certificate|term)\s*\|", passage.text, re.I)
            and "certificate" in (passage.context + passage.text).lower()
        } if kind == "certificate" else {}
        for passage in passages:
            for match in LINK.finditer(passage.text):
                label, target = match.groups()
                url = urljoin(passage.url, html.unescape(target))
                parts = urlsplit(url)
                if parts.scheme not in {"http", "https"}:
                    continue
                context = f"{label} {passage.context}".lower()
                if kind == "join":
                    valid = re.search(r"\b(?:join|become a member)\b", label, re.I) and not re.search(r"how to", label, re.I)
                    score = 3 * (parts.path in {"", "/"}) + 2 * ("join" in passage.url)
                elif kind == "locator":
                    valid = re.search(r"locator|find a (?:branch|location)|branch.{0,12}ATM", label, re.I)
                    score = 3 * ("contact" in passage.url)
                else:
                    target_page = url.split("#", 1)[0].rstrip("/")
                    published_schedule = target_page in schedules
                    valid = ("certificate" in context or published_schedule) and ("rate" in label.lower() or parts.fragment == "rates")
                    target_business = parts.path.startswith("/business") or urlsplit(passage.url).path.startswith("/business")
                    valid = valid and target_business == business
                    score = (3 * (parts.fragment == "rates") + 2 * published_schedule
                             + 2 * (target_page == passage.url.rstrip("/")))
                if valid:
                    options.append((score - 3 * passage.article, url, passage, match[0]))
        if options:
            _, url, passage, quote = max(options, key=lambda row: row[0])
            evidence = [(passage, quote)]
            destination = urlsplit(url)
            equivalents = sorted(
                options, key=lambda row: urlsplit(row[2].url).path.count("/")
            )
            seen = {passage.url}
            for _, target, source, excerpt in equivalents:
                target_parts = urlsplit(target)
                if (not source.article and source.url not in seen
                        and (target_parts.netloc, target_parts.path.rstrip("/"))
                        == (destination.netloc, destination.path.rstrip("/"))):
                    evidence.append((source, excerpt))
                    seen.add(source.url)
                if len(evidence) == 3:
                    break
            return cited(url, sid, evidence)
        return Answer("I can't confirm the requested link.", confident=False)

    def _hours(self, q, on, sid):
        service = "drive" if re.search(r"drive[ -](?:up|through|thru)", q) else "lobby"
        if re.search(r"holiday|christmas|thanksgiving|today|tomorrow", q):
            return Answer("I can't confirm a holiday or dated schedule from regular weekly hours.", confident=False)
        name = re.search(r"(?:the|at)\s+([\w -]+?)\s+branch", q)
        requested = words(name[1]) - {"for", "hours", "lobby", "drive", "up"} if name else set()
        grouped = {}
        for passage in self.passages:
            if passage.published and passage.published > on:
                continue
            if service not in passage.heading.lower() and not re.search(rf"\b{service}[^\n]*hours", passage.text, re.I):
                continue
            if requested and not requested <= words(passage.context + " " + passage.text):
                continue
            found = list(dict.fromkeys(match[0] for match in HOURS.finditer(clean(passage.text))))
            if found:
                key = passage.url, passage.heading
                entry = grouped.setdefault(key, (passage, [], []))
                entry[1].extend(row for row in found if row not in entry[1])
                entry[2].append((passage, passage.text))
        schedules = list(grouped.values())
        if not schedules:
            return Answer("I can't confirm the hours for that branch and service.", confident=False)
        schedules.sort(key=lambda row: (not row[0].article, len(row[1]), row[0].published or date.min), reverse=True)
        passage, found, evidence = schedules[0]
        text = "; ".join(found)
        if requested:
            if passage.article:
                text = f"I can't confirm current hours. An announcement dated {passage.published} lists {text}."
                return cited(text, sid, evidence, confident=False)
            return cited(text, sid, evidence)
        def schedule_key(rows):
            return re.sub(r"[.\s]", "", clean(";".join(rows)).lower()).replace("–", "-").replace("—", "-")

        times = set(re.findall(TIME, "; ".join(found), re.I))
        others = [(p, rows, raw) for p, rows, raw in schedules if rows != found and p.url != passage.url]
        others.sort(key=lambda row: len(times ^ set(re.findall(TIME, "; ".join(row[1]), re.I))), reverse=True)
        examples = []
        seen = {schedule_key(found)}
        for other, rows, raw in others:
            key = schedule_key(rows)
            if key not in seen:
                examples.append("; ".join(rows))
                seen.add(key)
                evidence += raw
            if len(examples) == 2:
                break
        if examples:
            text = f"Hours vary by branch. One published schedule is {text}. Other published schedules include " + " / ".join(examples) + "."
        else:
            text = f"One published schedule is {text}."
        text += " Which branch would you like to check?"
        evidence = evidence + [item for p, rows, raw in schedules[1:4] if rows == found for item in raw]
        answer = cited(text, sid, evidence)
        visible = [p for p in self.passages if not p.published or p.published <= on]
        locator = self._links("locator", visible, sid)
        if locator.confident:
            answer.text += f" Confirm current hours through the branch locator at {locator.text}"
            answer.sources.extend(locator.sources)
        return answer

    def _annual_count(self, q, passages, on, sid):
        request = re.search(r"how many\s+(.*?)\b(employees|members|volunteers)\s+(used|participated in|enrolled in)\s+(.+)", q)
        if not request:
            return None
        explicit = re.search(r"\b20\d{2}\b", q)
        relative = re.search(r"\b(last|previous|this) year\b", q)
        if not explicit and not relative:
            return None
        year = int(explicit[0]) if explicit else on.year - (relative[1] != "this")
        activity = re.sub(r"\b(?:in |during )?20\d{2}\b|\b(?:last|previous|this) year\b", "", request[4]).strip(" ?.")
        target = words(activity) - {"benefit", "program", "the"}
        scope = set(WORDS.findall(request[1])) - {"the", "your", "our"}
        count = re.compile(r"(?P<bound>(?:up to|about|approximately|nearly|at least|at most|less than|fewer than|more than|no more than|over|under|\d+\s*(?:[-–—]|to))\s*)?(?P<n>\d{1,3}(?:,\d{3})+|\d+)\s+(?P<scope>(?:[A-Za-z][\w'-]*\s+){0,2})" + request[2] + r"\s+" + request[3] + r"\s+(?P<activity>[^;.!?]*)", re.I)
        observations, partial = {}, []
        for passage in passages:
            for line in sentences(passage.text):
                reported = set(re.findall(r"\b20\d{2}\b", line))
                if len(reported) != 1:
                    continue
                reporting_year = int(next(iter(reported)))
                if reporting_year > min(year, on.year):
                    continue
                match = count.search(line)
                if not match or not scope <= set(WORDS.findall(match["scope"].lower())):
                    continue
                detail = re.split(r",?\s+(?:while|but|and \d+|not|instead of)\b", match["activity"], 1)[0]
                if not target <= words(detail):
                    continue
                if match["bound"]:
                    if reporting_year == year:
                        partial.append((passage, line))
                else:
                    number = match["n"].replace(",", "")
                    observations.setdefault(reporting_year, {}).setdefault(number, []).append((passage, line))
        found = observations.get(year, {})
        if len(found) == 1:
            evidence = next(iter(found.values()))
            return cited(evidence[0][1], sid, evidence)
        if len(found) > 1:
            return cited(f"The published counts for {year} disagree.", sid, [row for rows in found.values() for row in rows], False)
        text = f"I can't confirm an exact count for {year}."
        previous = [earlier for earlier in sorted(observations, reverse=True)
                    if earlier < year and len(observations[earlier]) == 1][:2]
        if previous:
            history = []
            for earlier in previous:
                number, evidence = next(iter(observations[earlier].items()))
                history.append(f"{int(number):,} in {earlier}")
                partial.extend(evidence)
            text += " Earlier reported counts for the same activity were " + " and ".join(history) + "."
        return cited(text, sid, partial, False)

    def fee(self, question, on, sid):
        q = question.lower().replace("’", "'")
        if not re.search(r"\b(?:fees?|costs?|charges?|prices?|how much)\b", q):
            return None
        return self._fee(q, self._rank(question, on), sid)

    def _fee(self, q, passages, sid):
        explicit = bool(re.search(r"\b(?:fees?|costs?|charges?|prices?)\b", q))
        if not explicit and not re.search(r"\bhow much\b", q):
            return None
        generic = words("fee fees cost charge charged price much pay paid business consumer current latest published now")

        def terms(text):
            text = re.sub(r"\breplac(?:e(?:ments?|d|s)?|ing)\b", "replace", text.lower())
            text = re.sub(r"\bnon[- ]?members?\b", "nonmember", text)
            text = re.sub(r"\b(?:personal|commercial)\b", lambda m: "consumer" if m[0] == "personal" else "business", text)
            text = re.sub(r"\bwire transfers?\b", "wire", text)
            return words(text) - generic

        target = terms(q)
        decline = Answer("I can't confirm a published fee for that service and scope.", confident=False)
        if not target or FEE_AMOUNT.search(q) or "%" in q:
            return decline
        scopes = {"rush", "lost", "stolen", "domestic", "international", "incoming", "outgoing", "nonmember", "member"}
        business = bool(re.search(r"\b(?:business|commercial)\b", q))
        options = []
        for p in passages:
            audience = re.search(r"\b(business|commercial|consumer|personal)\b", p.context, re.I)
            default_business = audience[1].lower() in {"business", "commercial"} if audience else None
            section_business = default_business
            for raw in p.text.splitlines():
                line = html.unescape(clean(raw))
                amounts = list(FEE_AMOUNT.finditer(line))
                audience = re.search(r"\b(business|commercial|consumer|personal)\b", line, re.I)
                label = terms(FEE_AMOUNT.sub("", line))
                if not amounts and not (target - scopes) <= label:
                    if audience and len(line) < 80:
                        section_business = audience[1].lower() in {"business", "commercial"}
                    elif re.search(r"\b(?:services?|charges?|fees?)\s*\|*\s*$", line, re.I) and len(line) < 80:
                        section_business = default_business
                    continue
                fee_context = p.context + " " + (line[:amounts[0].start()] if amounts else line)
                if not re.search(r"fees?|charges?|withdrawn|no longer|discontinued", fee_context, re.I):
                    continue
                unsupported = (len(amounts) != 1
                    or re.search(r"%|\b(?:if|unless|waiv\w*|up to|minimum|maximum|varies|after|before|first|less than|greater than|or|plus|effective|expir\w*|ended|ends|valid|as of)\b", line, re.I)
                    or re.search(r"\b(?:withdrawn|discontinued|no longer|previously|formerly|used to)\b", p.context + " " + line, re.I)
                    or re.search(r"\$\s*[\d,.]+\s*\*", raw))
                requested_scope, source_scope = target & scopes, label & scopes
                if not (target - scopes) <= label or not (requested_scope <= source_scope or source_scope <= requested_scope):
                    continue
                unsupported = unsupported or not target <= label or requested_scope != source_scope
                source_business = audience[1].lower() in {"business", "commercial"} if audience else section_business
                if business != bool(source_business) and not (unsupported and source_business is None):
                    continue
                rank = (not p.article, p.published or date.min)
                if unsupported:
                    options.append((rank, None, p, raw, line))
                    continue
                amount = amounts[0]
                value = Decimal(amount[1].replace(",", ""))
                unit = " ".join(line[amount.end():].strip(" |.:").lower().split())
                options.append((rank, (value, unit), p, raw, line))
        if not options:
            return None
        best = max(option[0] for option in options)
        leading = [option for option in options if option[0] == best]
        evidence = [(p, raw) for _, _, p, raw, _ in leading]
        if leading[0][1] is None or len({scope for _, scope, _, _, _ in leading}) != 1:
            return cited("I can't confirm a single fixed fee from the matching notices.", sid, evidence, False)
        winner = min(leading, key=lambda option: (option[2].url, option[3]))
        return cited(" ".join(winner[4].replace("|", " ").split()), sid, evidence)

    def answer(self, question, on, snapshot_id):
        q = question.lower().replace("’", "'")
        passages = self._rank(question, on)
        sid = snapshot_id
        fee = self._fee(q, passages, sid)
        if fee is not None:
            return fee
        if "routing" in q or re.search(r"\baba\b", q):
            found = []
            for p in passages:
                for line in sentences(p.text):
                    match = re.search(r"\brouting (?:transit )?number\b[^\d.]{0,35}(\d{9})(?!\d)", line, re.I)
                    if match and not re.search(r"recipient|beneficiary|receiving bank", line, re.I):
                        found.append((not p.article, match[1], p, line))
            if found:
                rank, number, p, line = max(found, key=lambda row: row[0])
                evidence = [(p, line) for priority, value, p, line in found if value == number and priority == rank]
                return cited(number, sid, evidence[:4])
        if re.search(r"\b(?:join|become a member)\b", q) and re.search(r"online|link|url", q):
            return self._links("join", passages, sid)
        if re.search(r"locator|branch.{0,15}(?:url|link)|(?:url|link).{0,30}branch", q):
            return self._links("locator", passages, sid)
        if re.search(r"\b(?:certificate|cd)\b", q) and re.search(r"link|url", q):
            return self._links("certificate", passages, sid, business=bool(re.search(r"\bbusiness\b", q)))
        if re.search(r"\b(?:lobby|drive[ -]up)\b", q) and re.search(r"hours|same|open", q):
            return self._hours(q, on, sid)
        if "address" in q and "branch" in q:
            entity = words(q) - words("address branch physical location")
            for p in self.passages:
                if p.published and p.published > on:
                    continue
                for match in ADDRESS.finditer(clean(p.text)):
                    if entity <= words(match[0] + " " + p.context):
                        return cited(match[0], sid, [(p, match[0])])
            return Answer("I can't confirm an address for that branch.", confident=False)
        annual = self._annual_count(q, passages, on, sid)
        if annual:
            return annual
        if re.search(r"how many.*branches", q):
            if re.search(r"\b(?:in|near)\b", q):
                return Answer("I can't confirm a complete branch count for that area.", confident=False)
            options = []
            for p in passages:
                for line in sentences(p.text):
                    match = re.search(r"\b(\d+)\s+branch office locations\b", line, re.I)
                    if match:
                        options.append((not p.article, p.published or date.min, p, line, match[1]))
            if options:
                _, _, p, line, count = max(options, key=lambda row: row[:2])
                return cited(f"The site reports {count} branch locations.", sid, [(p, line)])
        if "member" in q and re.search(r"eligible|who can|qualif", q):
            for p in passages:
                if not p.article and re.search(r"join|membership", p.context, re.I):
                    rows = [line for line in sentences(p.text) if re.search(r"live or work|belong to|family member|charter area|find us in", line, re.I)]
                    related = [other for other in self.passages if other.url == p.url]
                    rows += [line for other in related for line in sentences(other.text) if re.search(r"find us in|charter area", line, re.I)]
                    if rows:
                        rows = list(dict.fromkeys(rows))
                        return cited(" ".join(rows), sid, [(p, row) for row in rows])
        if "contact" in q and re.search(r"update|change", q):
            for p in passages:
                plain = clean(p.text)
                phone = PHONE.search(plain)
                if phone and re.search(r"specific account question|update.{0,35}contact", plain, re.I | re.S):
                    return cited(plain, sid, [(p, plain)])
        if re.search(r"\b(?:apr|apy|rates?|interest|fees?|limits?)\b", q):
            return None
        return self._sentence(q, passages, sid)

    def _sentence(self, q, passages, sid):
        options, query = [], words(q)
        requested_wallets = {name.lower() for name in WALLET.findall(q)}
        requested_year = re.search(r"\b20\d{2}\b", q)
        recognition = bool(query & {"recognition", "recognized", "award"})
        issuer = query - {"recognition", "recognized", "award", "received", "receive", "credit", "union"}
        for index, p in enumerate(passages):
            for line in sentences(p.text):
                tokens = words(line)
                if len(tokens) < 4 or line.startswith(("[", "|")):
                    continue
                matched = query & tokens
                score = 3 * len(matched) - index / 50
                if "branch" in q and re.search(r"close|open|full.service", q):
                    names = query - {"branch", "still", "open", "today", "full", "service", "banking", "members", "go", "close"} - set(MONTHS.lower().split())
                    names = {word for word in names if not word.isdigit()}
                    if not names <= words(p.context + " " + line):
                        continue
                    if "where" in q or "full-service" in q:
                        valid = re.search(r"same services|full.service branches|alternative locations", line, re.I)
                    else:
                        valid = parsed_date(line) and re.search(r"clos(?:e|ed|ing|ure)", line, re.I)
                elif recognition:
                    valid = (not issuer or bool(issuer & words(p.title))) and re.search(r"recogniz|rank|named|award", line, re.I)
                    if requested_year and p.published and p.published.year != int(requested_year[0]):
                        continue
                    score += (p.published or date.min).toordinal() / 100
                    if valid:
                        line = clean(p.text)
                elif re.search(r"\b(?:program|grant)\b", q):
                    subject = query - {"program", "grant"}
                    valid = subject <= words(line + " " + p.context) and re.search(r"provides?|offers?|assistance|grant|program", line, re.I)
                    if re.search(r"^(?:In|During) 20\d{2}|previously|formerly|used to", line) and not requested_year:
                        continue
                    score += 6 * bool(re.search(r"\$\s*\d", line)) + 3 * bool(re.search(r"currently|now", line, re.I))
                    if valid and re.search(r"^(?:This|The) (?:initiative|program|grant)", clean(p.text).split(". ")[-1]):
                        line = clean(p.text)
                elif "wallet" in q or requested_wallets:
                    supported_wallets = {name.lower() for name in WALLET.findall(line)}
                    if not requested_wallets <= supported_wallets:
                        continue
                    if re.search(r"lose|lost|stolen", q):
                        valid = re.search(r"lose|lost|stolen", line, re.I) and re.search(r"call|report|contact", line, re.I)
                    else:
                        valid = re.search(r"\b(?:add|use)\b", q) and re.search(r"add|compatible|support", line, re.I) and bool(supported_wallets)
                elif "student" in q and "loan" in q:
                    valid = "student" in words(p.context + " " + line) and re.search(r"repayment|flexib|defer", line, re.I)
                    score += 3 * (not p.article)
                else:
                    valid = query <= tokens and re.search(r"\bis\b|\bare\b|provides?|allows?", line, re.I)
                if valid:
                    options.append((score, p, line))
        if options:
            _, p, line = max(options, key=lambda row: row[0])
            return cited(line, sid, [(p, line)])
        return Answer("I can't confirm that from the website snapshots.", confident=False)
