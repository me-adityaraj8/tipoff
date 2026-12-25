"""Is it the right item, in the right version?

Decided by comparing names, so it works for the title of a listing and for the web address of a product
page alike. Every answer says why, and nothing here ever guesses: what a name doesn't mention is "unknown".
"""

import re
from typing import NamedTuple

from tipoff import phrases as say
from tipoff.models import Detail, Evidence, NewWatch, Watch
from tipoff.words import Words, words

LITTLE_WORDS = {"for", "the", "a", "an", "and", "of", "with", "in", "by"}
# Shops leave these out when the model says it already: "Sony WH-1000XM5", without "headphones".
OFTEN_LEFT_OUT = set(
    words(
        "phone smartphone mobile handset headphones earphones earbuds headset laptop notebook shoes sneakers "
        "tv television console tablet speaker camera watch smartwatch smart wireless bluetooth original "
        "apple galaxy men women 5g 4g edition"
    )
)
OPPOSITES = [("men", "women"), ("women", "men"), ("boy", "girl"), ("girl", "boy")]
# After the model's name, these make it another model: iPhone 17 → iPhone 17 Pro.
OTHER_MODELS = {"pro", "max", "plus", "mini", "ultra", "lite", "fe", "se", "edge", "neo", "turbo", "air"}
ACCESSORIES = [
    "extended warranty", "protection plan", "tempered glass", "screen guard", "screen protector",
    "back cover", "case", "cover", "charger", "cable", "skin", "strap", "sleeve", "pouch", "holder",
    "mount", "adapter", "sticker", "decal", "replacement", "wallet", "stand", "controller",
]  # fmt: skip
CONSOLES = {"playstation", "xbox", "nintendo"}  # many games have these in their names too
A_CONSOLE = {"console", "slim", "digital", "disc", "disk", "chassi", "oled", "bundle"}
_USED = r"(?:refurb\w*|renewed|pre-? ?owned|second-? ?hand|open-? ?box|(?:store )?display unit|demo unit)"
SECOND_HAND = re.compile(rf"\b{_USED}\b", re.I)
NOT_USED = re.compile(
    rf"\b(?:not|no|never|non)[ -](?:an? )?{_USED}(?:(?:, | or |, or )(?:an? )?{_USED})*", re.I
)
INCLUDED = {"with", "free", "include", "including", "plus", "bundle", "combo"}

UNITS = {  # how each kind of detail is measured
    "Screen": "inch",
    "Capacity": "ton",
    "Rating": "star",
    "Volume": "ml|l",
    "Weight": "kg|g",
    "Battery": "mah",
    "Refresh rate": "hz",
    "Power": "w",
}
MOST_MEMORY = 64  # GB. A bigger number is storage, even where a shop writes "8GB 256GB"
CLOTHING = {"xs", "s", "m", "l", "xl", "xxl", "2xl", "3xl", "4xl", "5xl", "xxxl"}


def compare(watch: Watch | NewWatch, title: str, seller: str = "", more: str = "") -> list[Evidence]:
    """The item first, then each detail. Words to avoid are only mentioned when they're there."""
    name = Words(title)
    found = [_product(watch.query or "", name, Words(seller))]
    found += [_detail(detail, name, Words(more)) for detail in watch.details]
    for phrase in watch.avoid:
        if all(word in name for word in words(phrase)):
            found.append(Evidence("version", "no", f"It says “{phrase}”, which you ruled out."))
    return found


def closest(watch: Watch | NewWatch, names: list[str]) -> list[str]:
    """The names that fit, the plainest first. If some confirm more of the details, only those.

    The order never changes by chance, so the same pages are followed at every check.
    """
    fitting = []
    for name in names:
        found = compare(watch, name)
        if all(one.verdict != "no" for one in found) and not (watch.condition == "new" and says_used(name)):
            confirmed = sum(one.verdict == "yes" for one in found)
            fitting.append((confirmed, len(name.split()), name))
    most = max((confirmed for confirmed, *_ in fitting), default=0)
    return [name for confirmed, _, name in sorted(fitting) if confirmed == most]


def says_used(text: str) -> str | None:
    found = SECOND_HAND.search(NOT_USED.sub("", text))
    return found[0].lower().removeprefix("store ") if found else None


# --- the item ---------------------------------------------------------------------


def wanted_words(query: str) -> tuple[list[str], list[str]]:
    """The words that must be there, and those that shops often leave out."""
    asked = [word for word in dict.fromkeys(words(query)) if word not in LITTLE_WORDS]
    strong = [word for word in asked if word not in OFTEN_LEFT_OUT]
    enough = len(strong) > 1 or any(c.isdigit() for word in strong for c in word)
    return (strong, [word for word in asked if word not in strong]) if enough else (asked, [])


def _product(query: str, name: Words, seller: Words) -> Evidence:
    asked = words(query)
    needed, optional = wanted_words(query)
    if problem := _accessory(asked, needed, name):
        return Evidence("product", "no", problem)
    # A brand's own shop doesn't repeat its name in every title, so the shop's name counts too.
    if missing := [word for word in needed if word not in name and word not in seller]:
        return Evidence("product", "no", _what_is_missing(query, missing, name))
    for this, other in OPPOSITES:
        if this in optional and this not in name and other in name:
            return Evidence("product", "no", f"It's for {other}, and you asked for {this}.")
    if _is_a_game(asked, name):
        return Evidence("product", "no", "It looks like a game or an extra for the console, not the console.")
    if other := _other_model(asked, needed, name):
        return Evidence(
            "product", "no", f"The title says “{other.capitalize()}”, so it's another model than “{query}”."
        )
    return Evidence("product", "yes", f"The name matches “{query}”.")


def _accessory(asked: list[str], needed: list[str], name: Words) -> str | None:
    text = f" {' '.join(name.list)} "
    for thing in ACCESSORIES:
        plain = words(thing)
        where = text.find(f" {' '.join(plain)} ")
        if where < 0 or set(plain) & set(asked):
            continue
        if not INCLUDED & set(text[:where].split()):  # "with charger" comes with the item itself
            return f"It's an accessory or an extra ({thing}), not the item itself."
    for before, word in zip(name.list, name.list[1:], strict=False):
        if before == "for" and needed and word == needed[0] and "for" not in asked:
            return "It's made for the item you want, and isn't the item itself."
    return None


def _is_a_game(asked: list[str], name: Words) -> bool:
    """Someone who only types "PS5" means the console."""
    known = {*CONSOLES, *A_CONSOLE, "sony", "microsoft", "serie", "switch", "gaming", "x", "s", "new"}
    if not CONSOLES & set(asked) or any(not (word in known or word.isdigit()) for word in asked):
        return False
    others = [word for word in name.list if word not in known and not word.isdigit()]
    return bool(others) and not A_CONSOLE & set(name.list)


def _what_is_missing(query: str, missing: list[str], name: Words) -> str:
    for word in missing:
        if word.isdigit():
            for other in name.list:  # 17e, 13r
                if re.fullmatch(rf"{word}[a-z]{{1,2}}", other):
                    return f"The title says “{other}”, and you asked for “{word}”."
    as_written = [word for word in query.split() if set(words(word)) & set(missing)]
    return f"The title doesn't mention “{' '.join(as_written or missing)}”."


def _other_model(asked: list[str], needed: list[str], name: Words) -> str | None:
    """A word like "max" right after the model's name, unless that's what they asked for."""
    last = max((i for i, word in enumerate(name.list) if word in needed or word in asked), default=None)
    if last is None:
        return None
    for i, word in enumerate(name.list):
        follows = i > 0 and name.list[i - 1] in {*needed, *asked}
        # "Air" also names shoes: in "Nike Air Zoom Pegasus 41" it doesn't follow the model.
        if word in OTHER_MODELS and word not in asked and follows and (word != "air" or i > last):
            return word
    return None


# --- the version ------------------------------------------------------------------


class Sizes(NamedTuple):
    storage: list[float]  # in GB
    memory: list[float]


def _detail(detail: Detail, name: Words, more: Words) -> Evidence:
    is_right, other = _look_for(detail, name)
    if is_right:
        return Evidence("version", "yes", f"{detail.name}: {detail.value}, as you asked.")
    if other:
        return Evidence("version", "no", f"{detail.name}: {other}, and you asked for {detail.value}.")
    if more.list and _look_for(detail, more)[0]:
        return Evidence("version", "yes", f"{detail.name}: {detail.value}, says the description.")
    return Evidence("version", "unknown", f"The title doesn't say the {detail.name.lower()}.")


def _look_for(detail: Detail, name: Words) -> tuple[bool, str]:
    """Whether the name has this detail, or else which other one it has."""
    text = " ".join(name.list)
    wanted = Words(detail.value).list
    if detail.name in ("Storage", "Memory"):
        found = getattr(sizes(text), detail.name.lower())
        asked = sizes(f"{' '.join(wanted)}{' ram' if detail.name == 'Memory' else ''}")
        right = {*asked.storage, *asked.memory} & set(found)
        return bool(right), "" if right or not found else _in_gb(found[0])
    if unit := UNITS.get(detail.name):
        found = _measures(text, unit)
        if detail.name == "Screen" and not found:
            found = [(round(size / 2.54), "inch") for size, _ in _measures(text, "cm")]
        asked = _measures(" ".join(wanted), unit)
        right = any(_same(one, other) for one in asked for other in found)
        others = [one for one in found if asked and one[1] == asked[0][1]]
        return right, "" if right or not others else f"{others[0][0]:g} {others[0][1]}"
    if detail.name in ("Colour", "Color"):
        colours = [words(colour) for colour in re.split(r"\s*/\s*|\s+or\s+", detail.value, flags=re.I)]
        if any(all(word in name.list for word in colour) for colour in colours):
            return True, ""
        found = re.search(rf"\b{say.COLOUR}\b", text)
        return False, found[0] if found else ""
    if detail.name == "Size":
        return _size(wanted, name.list)
    return bool(wanted) and all(word in name for word in wanted), ""


def sizes(title: str) -> Sizes:
    """Phones and laptops have two sizes in GB. The one called RAM, or else the small one, is the memory."""
    text, storage, memory = " ".join(words(title)), [], []
    for found in re.finditer(r"(\bram )?\b(\d+)(gb|tb)\b( (?:of )?(?:unified )?(?:ram|memory)\b)?", text):
        size = int(found[2]) * (1000 if found[3] == "tb" else 1)
        size = 1000 if size == 1024 else size
        (memory if found[1] or found[4] else storage).append(size)
    if not memory and len(storage) > 1 and min(storage) <= MOST_MEMORY:
        memory = [min(storage)]
        storage = [size for size in storage if size != memory[0]]
    elif not memory and len(storage) == 1 and storage[0] < MOST_MEMORY:
        memory = storage  # "RTX 5070 12GB". Either of the two, so it can't rule anything out
    return Sizes(storage, memory)


def _in_gb(size: float) -> str:
    return f"{size // 1000:g} TB" if size >= 1000 else f"{size:g} GB"


def _measures(text: str, units: str) -> list[tuple[float, str]]:
    found = re.findall(rf"\b(\d+(?:\.\d+)?) ?({units})\b", text)
    # Some shops lose the dot in their addresses. Nobody sells a 15 ton air conditioner.
    return [(float(size) / (10 if unit == "ton" and float(size) >= 10 else 1), unit) for size, unit in found]


def _same(one: tuple[float, str], other: tuple[float, str]) -> bool:
    return one[1] == other[1] and abs(one[0] - other[0]) <= 0.01 * one[0]


def _size(wanted: list[str], name: list[str]) -> tuple[bool, str]:
    """Shoes are "UK 9" or just "9" at the end, and clothes "XL"."""
    region = next((word for word in wanted if word in ("uk", "us", "eu")), "")
    size = next((word for word in reversed(wanted) if word != region), "")
    if size in CLOTHING:
        others = [word for word in name[-2:] if word in CLOTHING]
        return size in others, "" if size in others or not others else others[0].upper()
    for i, word in enumerate(name):
        if word in ("uk", "us", "eu") and i + 1 < len(name) and region in ("", word):
            return name[i + 1] == size, "" if name[i + 1] == size else f"{word.upper()} {name[i + 1]}"
    return bool(name) and name[-1] == size, ""
