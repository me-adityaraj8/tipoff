"""Comparing names the way people mean them.

Shops write "iPhone17 (256 GB)", "iphone-17-256gb" and "Apple iPhone 17, 256GB" for the same thing. Both
sides of every comparison are turned into the same plain words first: iphone, 17, 256gb.
"""

import re
import unicodedata

UNIT = re.compile(r"(\d+(?:\.\d+)?)[\s-]*(gb|tb|inch|cm|mm|ml|kg|mah|hz|mp|w|ton)(?![a-z0-9])")
SPELLED = [
    (re.compile(r"[\"”]|′′"), "inch "),  # ″ has become ′′ by then
    (re.compile(r"\binches\b"), "inch"),
    (re.compile(r"\bwatts?\b"), "w"),
    (re.compile(r"['’`]"), ""),  # men's
    (re.compile(r"\b(?:litres?|liters?|ltrs?)\b"), "l"),
    (re.compile(r"\bgray\b"), "grey"),
    (re.compile(r"\b(?:ps ?|playstationr)(?=[1-9]r?\b)"), "playstation "),  # PS5, and PlayStation®5
    (re.compile(r"\bair[ -]?condition(?:er|ing)?s?\b"), "ac"),
    (re.compile(r"\btelevision"), "tv"),
    (re.compile(r"\b(one|play|air|mac) (?=(?:plus|station|pods?|book)\b)"), r"\1"),  # one plus 13
    (re.compile(r"(?<=\d)(?:st|nd|rd|th)\b"), ""),  # 3rd generation
    (re.compile(r"(?<=[a-z0-9])(?<!gb)(?<!tb)(?<!ram)\+(?=[\s),]|$)"), " plus"),  # S25+
    (re.compile(r"(?<=\d),(?=\d{2,3}\b)"), ""),  # 1,000
    (re.compile(r"\b([a-z])-(?=[a-z]{3})"), r"\1"),  # t-shirt
    (re.compile(r"\b([a-z]{1,3})-(?=\d+[a-z]+\d)"), r"\1"),  # wh-1000xm5
    (re.compile(r"\b([a-z]{3,})(?=\d)"), r"\1 "),  # iphone17
    (re.compile(r"\b(\d+)(?=(?:pro|max|plus|mini|ultra|lite|air)\b)"), r"\1 "),  # 17pro
]
WORD = re.compile(r"\d+\.\d+[a-z]*|[a-z0-9]+")


def words(text: str) -> list[str]:
    """Plain words in order, in lower case, without plurals and with units joined to their numbers."""
    text = "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))
    for written, plain in SPELLED:
        text = written.sub(plain, text)
    return [_without_plural(word) for word in WORD.findall(UNIT.sub(r"\1\2 ", text))]


def _without_plural(word: str) -> str:
    if len(word) < 4 or not word.isalpha() or not word.endswith("s") or word.endswith(("ss", "us")):
        return word  # "plus" and "Asus" aren't plurals
    return word[:-2] if word.endswith(("ches", "shes", "sses", "xes")) else word[:-1]


class Words:
    """The words of a title. Ask with `in`, using a word that words() made."""

    def __init__(self, text: str):
        self.list = words(text)
        self._all = set(self.list)
        self._joined = "".join(self.list)

    def __contains__(self, word: str) -> bool:
        if word in self._all:
            return True
        if word.isdigit():  # "65W" is still a 65, but "17e" is no 17
            return any(UNIT.fullmatch(one) and one.startswith(word) and one[len(word)].isalpha()
                       for one in self.list if len(one) > len(word))  # fmt: skip
        if word.isalpha() and any(
            one.startswith(word) and one[len(word) :][:1].isdigit() for one in self.list
        ):
            return True  # the "wh" of wh1000xm5
        # Some shops join words, or cut a model code in two. A long word or a code can't be there by chance.
        is_code = (
            any(c.isdigit() for c in word) and any(c.isalpha() for c in word) and not UNIT.fullmatch(word)
        )
        return (is_code or len(word) >= 6) and word in self._joined
