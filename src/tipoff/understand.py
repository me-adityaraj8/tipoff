"""Turning one sentence into exact criteria, without AI.

"iPhone 17 256GB black under 75k, no refurbished ones" is a product, two details, a price and a condition.
Each step looks for one kind of thing, writes it down and crosses it out. What's left names the product.

It remembers which words said what, so the page can show how it was understood while you type.
"""

import calendar
import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from tipoff import phrases as say
from tipoff.airports import city_in, city_of
from tipoff.models import Channel, Detail, Kind, Sellers, WantedCondition

LONGEST = 500


@dataclass(frozen=True)
class Mark:
    """The words from `start` to `end` said something about the price, a detail and so on."""

    start: int
    end: int
    about: str


@dataclass
class Wish:
    """What a sentence asks for. Anything it doesn't mention stays empty."""

    kind: Kind = "shopping"
    product: str = ""
    link: str = ""
    details: list[Detail] = field(default_factory=list)
    avoid: list[str] = field(default_factory=list)
    wants: str = ""
    condition: WantedCondition = "new"
    sellers: Sellers = "any"
    target_price: int | None = None  # in paise
    check_every_hours: int | None = None
    channels: list[Channel] = field(default_factory=list)
    origin: str = ""
    place: str = ""
    starts_on: date | None = None
    ends_on: date | None = None
    people: int | None = None
    nonstop: bool = False
    marks: list[Mark] = field(default_factory=list)

    @property
    def title(self) -> str:
        title = " ".join([self.product, *(detail.value for detail in self.details)]).strip()[:120]
        starts_small = re.match(r"[a-z]+[A-Z]", title)  # iPhone, boAt
        return title if starts_small else title[:1].upper() + title[1:]


def understand(text: str, today: date | None = None) -> Wish:
    return _Reader(text, today or date.today()).read()


class _Reader:
    def __init__(self, text: str, today: date):
        self.left = text[:LONGEST]  # what no step has claimed yet
        self.today = today
        self.wish = Wish()

    def read(self) -> Wish:
        self._link()
        self._alerts()
        if self._kind_of_trip():
            self._people()
            self._days()
            self._price()
            self._trip()
        else:
            self._price()
            self._product()
        self.wish.marks.sort(key=lambda mark: mark.start)
        return self.wish

    def _take(self, pattern: str, about: str = "", within: tuple[int, int] = (0, LONGEST)) -> re.Match | None:
        """Find the first match, remember where it was, and cross it out."""
        found = re.compile(pattern, re.I).search(self.left, *within)
        if found and found[0].strip():
            self._cross_out(found, about)
            return found
        return None

    def _cross_out(self, found: re.Match, about: str = "") -> None:
        """Spaces of equal length take its place, so every later match still knows where it stands."""
        start, end = found.span()
        if about:
            words = self.left[start:end]
            before, after = len(words) - len(words.lstrip()), len(words) - len(words.rstrip())
            self.wish.marks.append(Mark(start + before, end - after, about))
        self.left = self.left[:start] + " " * (end - start) + self.left[end:]

    # --- for everything -----------------------------------------------------------

    def _link(self) -> None:
        begins = r"(?:(?<=\s)|^)"
        if found := self._take(r"\bhttps?://\S+", "link"):
            self.wish.link = found[0]
        elif found := self._take(rf"{begins}(?:localhost|127\.0\.0\.1):\d+/\S*", "link"):
            self.wish.link = f"http://{found[0]}"  # the practice shop
        elif found := self._take(rf"{begins}[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{{2,}}/\S*", "link"):
            self.wish.link = f"https://{found[0]}"

    def _alerts(self) -> None:
        for pattern, hours in say.HOURS:
            if found := self._take(say.CHECKING + pattern, "often"):
                times = int(found[1]) if found.lastindex else 1
                self.wish.check_every_hours = min(168, max(1, times * hours))
                break
        for pattern in say.CHANNELS:
            if found := self._take(pattern, "channel"):
                said = found[0].lower().replace("-", "")
                self.wish.channels = [channel for channel in ("email", "telegram") if channel in said]
                break

    def _price(self) -> None:
        for pattern in say.PRICES:
            if found := re.search(pattern, self.left, re.I):
                parts = found.groups()
                amounts = [(parts[n], parts[n + 1]) for n in range(0, len(parts), 2) if parts[n]]
                # "50 to 75k" means 50k to 75k. The higher one is the most they'd pay.
                unit = next((unit for _, unit in reversed(amounts) if unit), None)
                self.wish.target_price = max(_paise(digits, own or unit) for digits, own in amounts) or None
                self._cross_out(found, "price")
                return

    # --- products -----------------------------------------------------------------

    def _product(self) -> None:
        wish = self.wish
        if wish.link:
            return
        self._take(say.OPENING)
        self._take(say.CLOSING)
        self._take(say.DROPS)
        if self._take(say.SELLERS, "sellers"):
            wish.sellers = "known"
        for pattern, condition in say.CONDITIONS:
            if self._take(pattern, "condition"):
                wish.condition = condition
                break
        self._avoid()
        self._details()
        while self._take(say.CHATTER):
            pass

        # The first part names the product. What follows a comma is a wish in their own words.
        parts = [part for part in re.finditer(r"(?:[^,;.!?]|[.](?=\S))+", self.left) if _tidy(part[0])]
        if not parts:
            return
        for pattern in say.WISHES:
            if found := self._take(pattern, "wish", within=parts[0].span()):
                self._add_wish(found[0])
        for part in parts[1:]:
            self._add_wish(part[0])
            self._mark(part.span(), "wish")
        wish.product = _as_a_name(_tidy(self.left[slice(*parts[0].span())]))
        self._mark(parts[0].span(), "product", only=wish.product)

    def _avoid(self) -> None:
        while found := self._take(say.AVOID, "avoid"):
            for phrase in re.split(say.OR, found[1], flags=re.I):
                phrase = re.sub(r"^(?:the|an?|any|in)\s+", "", phrase.strip().lower())
                if phrase and phrase not in self.wish.avoid:
                    self.wish.avoid.append(phrase)

    def _details(self) -> None:
        details = self.wish.details
        for name, pattern, written in say.DETAILS:
            if any(detail.name == name for detail in details):
                continue
            if found := self._take(pattern, "detail"):
                value = next(part for part in found.groups() if part).replace(",", "")
                if name == "Size":
                    value = re.sub(r"^(UK|US|EU)\s?", r"\1 ", value.upper())
                details.append(Detail(name=name, value=written.format(value)))
        without_names = re.sub(say.NOT_A_COLOUR, lambda name: "_" * len(name[0]), self.left, flags=re.I)
        if found := re.search(say.A_COLOUR, without_names, re.I):
            self._cross_out(found, "detail")
            colours = [colour.title() for colour in re.split(r"\s*(?:/|\bor\b)\s*", found[1], flags=re.I)]
            details.append(Detail(name="Colour", value=" or ".join(list(dict.fromkeys(colours))[:4])))

    def _add_wish(self, words: str) -> None:
        self.wish.wants = ", ".join(filter(None, [self.wish.wants, _tidy(words)]))

    def _mark(self, span: tuple[int, int], about: str, only: str = "") -> None:
        """Mark each run of words. With `only`, just those, so an "in" that joined them stays plain."""
        wanted = only.lower().split()
        for run in re.finditer(r"\S+(?: \S+)*", self.left[slice(*span)]):
            words = list(re.finditer(r"\S+", run[0]))
            if wanted:
                words = [word for word in words if word[0].strip(",;:.!?").lower() in wanted]
            if words:
                begin = span[0] + run.start()
                self.wish.marks.append(Mark(begin + words[0].start(), begin + words[-1].end(), about))

    # --- trips --------------------------------------------------------------------

    def _kind_of_trip(self) -> bool:
        if not self.wish.link:
            for kind, pattern in say.TRIPS.items():
                if re.search(pattern, self.left, re.I):
                    self.wish.kind = kind
                    return True
        return False

    def _people(self) -> None:
        for pattern in say.PEOPLE:
            if found := self._take(pattern, "people"):
                self.wish.people = say.IN_WORDS.get(found[1].lower()) or int(found[1])
                break
        if self._take(say.NONSTOP, "nonstop"):
            self.wish.nonstop = self.wish.kind == "flight"

    def _days(self) -> None:
        wish = self.wish
        if found := self._take(say.SAME_MONTH, "days"):
            first, last, month, year = found.groups()
            wish.starts_on, wish.ends_on = self._day(first, month, year), self._day(last, month, year)
        elif found := self._take(say.TWO_DAYS, "days"):
            wish.starts_on = self._read_day(found["first"])
            wish.ends_on = self._read_day(found["last"], after=wish.starts_on)
        elif found := self._take(say.ONE_DAY, "days"):
            wish.starts_on = self._read_day(found["first"])
            if back := self._take(say.AND_BACK, "days"):
                wish.ends_on = self._read_day(back["last"], after=wish.starts_on)
        elif self._take(r"\bday\s+after\s+tomorrow\b", "days"):
            wish.starts_on = self.today + timedelta(days=2)
        elif found := self._take(r"\b(today|tonight|tomorrow)\b", "days"):
            wish.starts_on = self.today + timedelta(days=found[1].lower() == "tomorrow")
        elif found := self._take(r"\b(?:(this|next|coming)\s+)?weekend\b", "days"):
            weeks = (found[1] or "").lower() == "next"
            wish.starts_on = self.today + timedelta(days=(5 - self.today.weekday()) % 7, weeks=weeks)
            wish.ends_on = wish.starts_on + timedelta(days=1)
        elif found := self._take(say.A_WEEKDAY, "days"):
            ahead = (say.WEEKDAYS[found[1].lower()] - self.today.weekday()) % 7
            wish.starts_on = self.today + timedelta(days=ahead or 7)
        elif wish.kind == "event" and (found := self._take(rf"\bin\s+{say.MONTH}(?=\W|$)", "days")):
            month = self._day("1", found[1], after=self.today.replace(day=1))
            wish.starts_on = month
            wish.ends_on = month.replace(day=calendar.monthrange(month.year, month.month)[1])

    def _read_day(self, words: str, after: date | None = None) -> date | None:
        if found := re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", words):
            return _date(*map(int, found.groups()))
        if found := re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(?:20)?(\d\d))?", words):
            day, month, year = found.groups()
            return self._day(day, calendar.month_abbr[min(12, int(month))], year and f"20{year}", after)
        month = re.search(say.MONTH, words, re.I)[1]
        numbers = re.findall(r"\d+", words)
        year = next((number for number in numbers if len(number) == 4), None)
        return self._day(next(number for number in numbers if len(number) < 3), month, year, after)

    def _day(self, day: str, month: str, year: str | None = None, after: date | None = None) -> date | None:
        """Without a year, it's the next one to come."""
        number = say.MONTHS.get(month.lower(), 0)
        if year:
            return _date(int(year), number, int(day))
        after = after or self.today
        this_year = _date(after.year, number, int(day))
        if this_year and this_year >= after:
            return this_year
        return _date(after.year + 1, number, int(day))

    def _trip(self) -> None:
        wish = self.wish
        for pattern in (say.TIME_OF_DAY, say.PER_NIGHT, say.CLOSING, say.OPENING):
            self._take(pattern)
        while self._take(say.CHATTER):
            pass
        name = r"([a-z][a-z .'-]*?)"
        end = r"(?=\s{2,}|\s*[,;.]|\s*$|\s+(?:on|for|in|from|with|and|this|next|under|below)\b)"
        if wish.kind == "flight":
            self._take(say.ITS_KIND["flight"])
            if found := self._take(rf"\bto\s+{name}\s+from\s+{name}{end}", "place"):
                wish.place, wish.origin = _city(found[1]), _city(found[2])
            elif found := self._take(rf"\b(?:from\s+)?{name}\s+to\s+{name}{end}", "place"):
                wish.origin, wish.place = _city(found[1]), _city(found[2])
            return

        if found := self._take(rf"\b(?:in|at|near)\s+{name}{end}", "place"):
            wish.place = _city(found[1])
        elif wish.kind == "event" and (city := city_in(self.left)):  # "Coldplay tickets Mumbai"
            wish.place = city_of(self._take(rf"\b{re.escape(city)}\b", "place")[0])
        self._take(say.ITS_KIND[wish.kind])
        self._take(r"^\s*(?:for|to|of)\b")
        words = _tidy(re.split(r"[,;]", self.left.strip(" ,;"))[0])
        if words and words.lower() not in ("festival", "festivals", "music festival"):
            wish.product = words
            self._mark((0, len(self.left)), "product", only=words)


def _paise(digits: str, unit: str | None) -> int:
    size = say.SIZES.get((unit or "").lower().rstrip("s"), 1)
    return round(float(digits.replace(",", "")) * size * 100)


def _date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _tidy(words: str) -> str:
    """Take off what only joined it to its neighbours."""
    around = " ,;:.!?|-–"
    words, before = " ".join(words.split()).strip(around), None
    while words != before:
        before = words
        if not re.match(r"(?:for|with)\s", words, re.I):  # "for college" is a whole wish
            words = re.sub(rf"^{say.LOOSE_ENDS}\s+(?=\S)", "", words, flags=re.I)
        words = re.sub(rf"\s+{say.LOOSE_ENDS}$", "", words, flags=re.I).strip(around)
    return "" if re.fullmatch(rf"{say.LOOSE_ENDS}|\W*", words, re.I) else words


def _as_a_name(words: str) -> str:
    """Brand names as they write themselves, and model codes in capitals: MacBook Air M4."""
    named = " ".join(say.PROPER.get(word, word) for word in words.split())
    for written, name in say.JOINED.items():
        named = re.sub(written, name, named, flags=re.I)
    return re.sub(r"\b[a-hj-z]\d{1,2}\b", lambda code: code[0].upper(), named)


def _city(words: str) -> str:
    return " ".join(words.split()).strip(" .'-").title()
