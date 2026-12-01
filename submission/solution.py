"""Keep complete crawls separate and answer using the selected crawl's evidence."""
from bisect import bisect_right
import calendar
from datetime import date, datetime
import re

from contract import Answer, Conflict, Snapshot
from rates import RateIndex
from text import TextIndex


MONTHS = {name.lower(): month for month in range(1, 13)
          for name in (calendar.month_name[month], calendar.month_abbr[month])}
MONTHS["sept"] = 9
QUESTION_DATE = re.compile(
    r"\b(?:as of|on)\s+(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2}(?:\d{2})?"
    r"|(?:Jan\w*|Feb\w*|Mar\w*|Apr\w*|May|Jun\w*|Jul\w*|Aug\w*|Sep\w*|Oct\w*|Nov\w*|Dec\w*)"
    r"\.?\s+(?:\d{1,2}(?:st|nd|rd|th)?,?\s+)?\d{4})\b", re.I,
)


def question_date(question: str, as_of: str | None) -> tuple[str, date | None]:
    if len(list(QUESTION_DATE.finditer(question))) > 1:
        raise ValueError("Ask about one date at a time")
    if as_of is not None:
        return QUESTION_DATE.sub("", question), date.fromisoformat(as_of)
    match = QUESTION_DATE.search(question)
    if match is None:
        return question, None
    raw = re.sub(r"(\d)(st|nd|rd|th)", r"\1", match[1]).replace(",", "").replace(".", "")
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%B %d %Y", "%b %d %Y"):
        try:
            return QUESTION_DATE.sub("", question), datetime.strptime(raw, fmt).date()
        except ValueError:
            pass
    month_year = re.fullmatch(r"([A-Za-z]+) (\d{4})", raw)
    if month_year and month_year[1].lower() in MONTHS:
        month, year = MONTHS[month_year[1].lower()], int(month_year[2])
        return QUESTION_DATE.sub("", question), date(year, month, calendar.monthrange(year, month)[1])
    raise ValueError("Invalid date")


def decline() -> Answer:
    return Answer("I can't confirm that from the website snapshots.", confident=False)


class Crawl:
    def __init__(self, snapshot: Snapshot):
        self.id = snapshot.snapshot_id
        self.urls = frozenset(page.url for page in snapshot.pages)
        self.rates = RateIndex(snapshot.pages)
        self.text = TextIndex(snapshot.pages)


class Knowledge:
    def __init__(self):
        self._dates: list[date] = []
        self._crawls: dict[date, Crawl] = {}

    def ingest(self, snapshot: Snapshot) -> None:
        on = date.fromisoformat(snapshot.taken_on)
        if any(crawl.id == snapshot.snapshot_id and earlier != on for earlier, crawl in self._crawls.items()):
            raise ValueError("A snapshot ID cannot refer to different crawl dates.")
        crawl = Crawl(snapshot)
        if on not in self._crawls:
            self._dates.insert(bisect_right(self._dates, on), on)
        self._crawls[on] = crawl

    def answer(self, question: str, as_of: str | None = None) -> Answer:
        if not self._dates:
            return decline()
        if re.search(r"\b(?:compare|versus|difference|changed|since)\b", question, re.I):
            return Answer("Please ask about one product, tier, and date at a time.", confident=False)
        try:
            question, requested = question_date(question, as_of)
        except ValueError:
            return decline()
        on = requested or self._dates[-1]
        position = bisect_right(self._dates, on) - 1
        if position < 0:
            return decline()
        crawl = self._crawls[self._dates[position]]
        answer = crawl.rates.answer(question, on, crawl.id)
        if answer is None:
            answer = self._fee(question, on, position)
        if answer is None:
            answer = crawl.text.answer(question, on, crawl.id)
        return answer if answer is not None else decline()

    def _fee(self, question: str, on: date, position: int) -> Answer | None:
        if not re.search(r"\b(?:fees?|costs?|charges?|prices?|how much)\b", question, re.I):
            return None
        later_urls = set()
        for observed in reversed(self._dates[:position + 1]):
            crawl = self._crawls[observed]
            answer = crawl.text.fee(question, on, crawl.id)
            if answer is not None:
                if not answer.confident:
                    return answer
                if any(source.url in later_urls for source in answer.sources):
                    return decline()
                if observed != self._dates[position]:
                    answer.text = f"Last published fee, observed {observed}: {answer.text} No later fee notice was found."
                return answer
            later_urls.update(crawl.urls)
        return None

    def conflicts(self) -> list[Conflict]:
        reports = {}
        for on in self._dates:
            crawl = self._crawls[on]
            for conflict in crawl.rates.conflicts(on, crawl.id):
                key = conflict.topic, tuple(sorted(conflict.values)), conflict.resolution
                reports[key] = conflict
        return sorted(reports.values(), key=lambda conflict: (conflict.topic, tuple(conflict.values)))


def build() -> Knowledge:
    return Knowledge()
