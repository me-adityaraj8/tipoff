"""The words people use for prices, conditions, colours and so on, as patterns for understand.py."""

import calendar


def any_of(words: str) -> str:
    """ "red blue" → (?:red|blue). An underscore stands for a space."""
    return "(?:" + "|".join(words.split()).replace("_", r"\s+") + ")"


# --- prices -----------------------------------------------------------------------

SIGN = r"(?:₹|\$|€|£|\brs\.?|\binr\b|\busd\b)"
SIZES = {"lakh": 10**5, "lac": 10**5, "l": 10**5, "k": 1000, "thousand": 1000, "crore": 10**7, "cr": 10**7}
NUMBER = r"(\d[\d,]*(?:\.\d+)?)\s*(lakhs?|lacs?|l\b|k\b|thousand|crores?|cr\b)?"
RUPEES = r"(?:rupees?\b|rs\b\.?|inr\b|/-)"
AMOUNT = rf"{SIGN}?\s*{NUMBER}(?:\s*{RUPEES})?"
UNITS = any_of(
    r"inch \" ” ″ lit watt gram people % (?:cm|mm|gb|tb|mb|mah|w|ml|kg|g|gm|hz|mp|ton|x)\b "
    r"(?:hour|hr|day|week|month|year|person|adult|guest|night|star)s?\b"
)
NO_UNIT = rf"(?![\d.,]*\s*-?\s*{UNITS})"  # "under 2 kg" isn't a price
AT_MOST = any_of(
    "under below less_than lower_than cheaper_than no_more_than not_more_than at_most at_or_below within "
    "up_?to around about for_less_than for_under budget_of budget_is budget"
)
# "Air Max 270" and "Pro Max 512" are names.
UNDER = rf"(?:\b(?:my\s+)?{AT_MOST}\b|(?<!\bair )(?<!\bpro )\bmax(?:imum)?(?:\s+of|\s+price)?\b|<=?|≤)"
OR_LESS = (
    r"(?:or\s+(?:less|below|under|lower|cheaper)|max(?:imum)?\b|budget\b|tops\b"
    r"|(?:se|ke)\s+(?:kam|andar|neeche)\b)"  # "75k se kam"
)
PLAIN = r"(\d{4,}|\d[\d,]*,\d{3}|\d+(?:\.\d+)?(?=\s*(?:k|lakhs?|lacs?)\b))\s*(k\b|lakhs?|lacs?)?"
DASH = r"\s*(?:-|–|to)\s*"
PRICES = [  # the clearest ones first
    rf"\bbetween\s+{AMOUNT}\s*(?:and|to|-|–)\s*{AMOUNT}{NO_UNIT}",
    rf"{UNDER}\s*{AMOUNT}{DASH}{AMOUNT}{NO_UNIT}",
    rf"{SIGN}\s*{NUMBER}{DASH}{AMOUNT}{NO_UNIT}",
    rf"\b{NUMBER}{DASH}{NUMBER}\s*{RUPEES}",
    rf"{UNDER}\s*{AMOUNT}{NO_UNIT}",
    rf"{AMOUNT}\s*{OR_LESS}",
    rf"\bfor\s+{SIGN}\s*{NUMBER}{NO_UNIT}",
    rf"\bfor\s+{PLAIN}{NO_UNIT}",
    rf"{SIGN}\s*{NUMBER}{NO_UNIT}",
    rf"\b{NUMBER}\s*{RUPEES}",
    r"\b(\d+(?:\.\d+)?)\s*(k|lakhs?|lacs?)\b",
]

# --- condition and sellers --------------------------------------------------------

USED = r"(?:refurb(?:ished)?|renewed|used|second[\s-]?hand|pre-?(?:owned|loved)|open[\s-]?box)"
THINGS = r"(?:\s+(?:ones?|items?|units?|phones?|products?|pieces?))?"
SEALED = r"sealed(?:\s+(?:pack|box))?"
CONDITIONS = [
    (rf"\b(?:no|not|never|without|except|avoid)\s+(?:an?\s+|any\s+)?{USED}{THINGS}\b", "new"),
    (
        rf"\b(?:new\s+(?:or|and)\s+)?(?:even\s+|also\s+)?{USED}{THINGS}"
        r"(?:\s+(?:is\s+|are\s+)?(?:ok(?:ay)?|fine|too|also|works))?\b",
        "any",
    ),
    (r"\b(?:in\s+)?any\s+condition\b", "any"),
    (
        rf"\b(?:only\s+)?(?:brand[\s-]new|{SEALED}|new(?!\s+(?:balance|york|era|zealand)))"
        rf"(?:\s+(?:and\s+)?{SEALED})?{THINGS}(?:\s+only)?\b",
        "new",
    ),
]
KNOWN = any_of("big known well-known well_known trusted reputed reputable reliable official verified major")
SHOPS = any_of("shops? stores? sellers? retailers? sites? websites? dealers? resellers?")
SELLERS = (
    r"\b(?:only\s+)?(?:(?:from|at|by)\s+)?(?:only\s+)?(?:an?\s+|the\s+)?"
    rf"(?:{KNOWN}|authori[sz]ed)\s+{SHOPS}(?:\s+only)?\b"
)

# --- how often, and where to send alerts ------------------------------------------

HOURS = [
    (r"\bevery\s+(\d+)\s*(?:hours?|hrs?)\b", 1),
    (r"\bevery\s+(\d+)\s*days?\b", 24),
    (r"\b(?:every\s+hour|hourly)\b", 1),
    (r"\btwice\s+(?:a\s+day|per\s+day|daily)\b", 12),
    (r"\b(?:every\s+(?:day|morning|evening|night)|once\s+a\s+day|daily)\b", 24),
    (r"\b(?:every\s+week|once\s+a\s+week|weekly)\b", 168),
]
CHECKING = r"(?:\b(?:and\s+)?(?:check|look|search)(?:ing)?\s+(?:it\s+)?(?:again\s+)?)?"
CHANNEL = r"(?:telegram|e-?mail)"
CHANNELS = [
    r"(?:,?\s*\b(?:and\s+)?(?:send\s+(?:me\s+)?(?:it|alerts?)|alert|notify|tell|message|ping)(?:\s+me)?\s+)?"
    rf"\b(?:on|by|via|through|over|to\s+my)\s+{CHANNEL}(?:\s*(?:and|,|&)\s*{CHANNEL})*\b",
    rf"(?:\band\s+)?\b{CHANNEL}\s+me\b",
]

# --- softer wishes ----------------------------------------------------------------

# What a purchase is for can't be checked by comparing words. "Case for iPhone 17" names the product.
PURPOSES = any_of(
    r"college school uni(?:versity)? office work home travel\w* gym gaming everyday daily video photo\w* "
    r"music coding programming students? mom mum mother dad father parents? wife husband brother sister "
    r"son daughter friend girlfriend boyfriend me myself long small big flat wide dry oily sensitive "
    r"flights? trips?"
)
WISHES = [
    r"\bwith\s+(?!case\b|charger\b)[a-z][^,;.]*",
    rf"\bfor\s+(?:my\s+|an?\s+|the\s+|our\s+)?{PURPOSES}\b[^,;.]*",
    r"\b(?:that|which)\s+[^,;.]+",
    r"\bnot\s+\w+er\s+than\s+\w+(?:\s+\w+)?",
    r"\b(?:lightweight|comfortable|durable|sturdy|long[\s-]lasting|quiet|waterproof)\b",
]

# --- details ----------------------------------------------------------------------

COLOURS = any_of(
    "black white blue navy red maroon green teal yellow orange pink purple violet lavender silver gold "
    "golden gr[ae]y graphite beige brown khaki bronze copper midnight starlight sage coral turquoise "
    "charcoal ivory"
)
SHADES = any_of(
    "space midnight dark light sky navy royal mist deep cosmic rose matte jet pale soft hot natural desert "
    "pacific sierra alpine off olive forest pearl ice icy baby wine ocean stone titanium"
)
COLOUR = rf"(?:(?:{SHADES}\s+)?{COLOURS}|(?:natural|desert|black|white|blue)\s+titanium)(?:\s+titanium)?"
A_COLOUR = rf"\b(?:in\s+)?({COLOUR}(?:\s*(?:/|\bor\b)\s*{COLOUR})*)(?:\s+colou?r)?\b"
NOT_A_COLOUR = (
    r"\b(?:black\s+(?:shark|(?:&|\+|and)?\s*decker)|blue\s+(?:yeti|star)|red\s+(?:bull|magic|chief|tape)"
    r"|orange\s+(?:pi|juice)|golden\s+goose|green\s+(?:soul|tea)|lavender\s+oil)\b"
)
STORED = r"(?:\s*(?:storage|rom|ssd|hdd|model|variant|version)\b)?"
DETAILS = [  # name, pattern, how it is written
    ("Memory", r"\b(\d+)\s?gb\s*(?:of\s+)?(?:unified\s+)?(?:ram|memory)\b|\bram\s*(\d+)\s?gb\b", "{} GB"),
    ("Memory", r"\b(\d+)\s?(?:gb)?\s*[/+]\s*(?=\d+\s?(?:gb|tb)\b)", "{} GB"),  # 8/256GB
    ("Memory", r"\b(\d\d?)\s?gb\b(?=\s+(?:128|256|512)\s?gb\b|\s+[12]\s?tb\b)", "{} GB"),  # 16GB 512GB
    ("Memory", r"(?:(?<=\b[rg]tx\s\d{4}\s)|(?<=\brx\s\d{4}\s))(\d+)\s?gb\b", "{} GB"),  # a graphics card
    ("Storage", rf"\b(\d+)\s?gb\b{STORED}", "{} GB"),
    ("Storage", r"(?<=[a-z\d]\s)\b(128|256|512)\b(?!\s*(?:-|gb|tb|mb|\d))", "{} GB"),  # iphone 17 256
    ("Storage", rf"\b(\d+)\s?tb\b{STORED}", "{} TB"),
    ("Screen", r"\b(\d+(?:\.\d+)?)\s*-?\s*(?:inch(?:es)?\b|[\"”″])(?:\s+(?:screen|display)\b)?", "{} inch"),
    ("Capacity", r"\b(\d+(?:\.\d+)?)\s*tons?\b", "{} ton"),
    ("Rating", r"\b([1-5])[\s-]*stars?\b", "{} star"),
    ("Volume", r"\b(\d+)\s*ml\b", "{} ml"),
    ("Volume", r"\b(\d+(?:\.\d+)?)\s*(?:litres?|liters?|ltrs?)\b", "{} L"),
    ("Weight", r"\b(\d+(?:\.\d+)?)\s*kg\b", "{} kg"),
    ("Battery", r"\b(\d[\d,]*)\s*mah\b", "{} mAh"),
    ("Refresh rate", r"\b(\d+)\s*hz\b", "{} Hz"),
    ("Power", r"\b(\d+)\s*w(?:atts?)?\b", "{} W"),
    ("Size", r"\b(?:size\s+)?((?:uk|us|eu)\s?\d+(?:\.5)?)\b", "{}"),
    ("Size", r"\bsize\s+(\d+(?:\.5)?|x{0,3}[sl]|m|[2-5]xl)\b", "{}"),
]

# --- what to leave out ------------------------------------------------------------

LEFT_OUT = r"(?:the\s+|an?\s+|any\s+|in\s+)?[a-z][\w'-]*(?:\s+(?!or\b|and\b)[a-z][\w'-]*)?"
OR = r"\s*(?:,|/|\bor\b|\band\b|\bnor\b)\s*"
AVOID = (  # "No 5" is a name, and "not older than" a wish
    r"\b(?:but\s+)?(?:not|no|except(?:\s+for)?|excluding|without|avoid|other\s+than)\s+"
    rf"(?!\d|more\b|less\b|\w+er\s+than\b)({LEFT_OUT}(?:{OR}{LEFT_OUT})*)"
)

# --- words around the request -----------------------------------------------------

TELL_ME = r"(?:tell|alert|notify|ping|inform|message|let)\s+me"
OPENING = (  # "Watch the PS5" is an order, but "watch strap" is a product
    r"^\W*(?:(?:hi|hey|hello|please|kindly|can\s+you|could\s+you|just)\b[\s,]*)*"
    r"(?:what(?:'|’)?s\s+the\b"
    r"|(?:where|how)\s+can\s+i\s+(?:buy|get|find)\b"
    r"|(?:i(?:'|’)?m\s+|i\s+am\s+|we(?:'|’)?re\s+)?looking\s+for\b"
    r"|(?:i\s+)?(?:want|need|would\s+like)(?:\s+to\s+buy)?\b"
    r"|(?:find|get|buy|track|monitor|search|look)(?:\s+(?:me|for|out\s+for))*\b"
    r"|watch(?:\s+out\s+for|(?=\s+(?:the|an?|this|my)\b))"
    rf"|{TELL_ME}\s+(?:know\s+)?(?:when|if|once|about)\b)?"
    r"\s*(?:(?:an?|the|some|any|this)\b)?"
)
CLOSING = (
    rf"[\s,;.]*\b(?:and|then)\s+(?:please\s+)?(?:{TELL_ME}|(?:send|give)\s+me\s+(?:an?\s+)?alerts?)\b[^,;]*$"
    rf"|\b{TELL_ME}\s+(?:know\s+)?(?:when|if|once|as\s+soon\s+as)\b[^,;]*$"
    r"|\b(?:when|if|once)\s+(?:it|its\s+price|the\s+price|it(?:'|’)?s)\b[^,;]*$"
    r"|\b(?:please|thanks|thank\s+you|for\s+me)\b"
)
DROPS = (
    r"\b(?:(?:its|the)\s+)?(?:price\s+)?(?:drops?|falls?|goes(?:\s+down)?|comes\s+down|gets\s+cheaper"
    r"|is\s+(?:available|back|in\s+stock)|costs?)\b(?:\s+to\b)?"
)
CHATTER = (
    r"\b(?:(?:an?\s+)?(?:good\s+|new\s+|nice\s+)?pairs?\s+of|best|cheap(?:est)?|affordable|good|nice|decent"
    r"|deals?\s+(?:on|for)|price(?:\s+of(?:\s+the)?)?|offers?\s+on)\b"
)
LOOSE_ENDS = any_of("in with and or for at on of by from to is but only the an? colou?r")

# --- names ------------------------------------------------------------------------

NAMES = """
    iPhone iPad iMac MacBook AirPods Apple Samsung Galaxy Google Pixel Sony PlayStation PS5 PS4 Xbox Nintendo
    OnePlus Redmi Xiaomi Realme Vivo Oppo Motorola Nokia Nothing LG TCL Bosch Dyson Philips Dell HP Lenovo
    Asus Acer MSI Nike Adidas Puma Asics Reebok Skechers Levis Zara Titan Casio Fossil Garmin Fitbit Bose JBL
    boAt Sennheiser Logitech Canon Nikon GoPro DJI Kindle Echo Lego IKEA Dior Chanel Air Pro Max Plus Mini
    Ultra Note SSD HDD TV AC RTX GTX OLED QLED USB RAM
"""
PROPER = {name.lower(): name for name in NAMES.split()}
JOINED = {
    r"\bapple watch\b": "Apple Watch",
    r"\bone ?plus\b": "OnePlus",
    r"\bair ?pods\b": "AirPods",
    r"\bplay ?station\b": "PlayStation",
}

# --- trips ------------------------------------------------------------------------

EARLY = r"^\W*(?:\w+\s+){0,3}?"  # "headphones, comfortable for long flights" is no flight
TRIPS = {
    "flight": EARLY + r"(?:flights?|fly|flying|air\s?tickets?)\b.*\bto\b",
    "hotel": EARLY + r"(?:hotels?|resorts?|hostels?|homestays?)\b.*\b(?:in|at|near)\b",
    "event": r"\b(?:concerts?|festivals?|tickets?|gigs?|live\s+show|stand-?up)\b",
}
ITS_KIND = {  # words that only say what kind of trip it is
    "flight": r"\b(?:flights?|fly(?:ing)?|air\s?tickets?|tickets?)\b",
    "hotel": r"\b(?:hotels?|resorts?|hostels?|homestays?|rooms?|stays?)\b",
    "event": r"\b(?:live\s+)?(?:concerts?|gigs?|tickets?|show)\b(?:\s+(?:for|to|of)\b)?",
}
IN_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
PEOPLE = [
    r"\bfor\s+(\d|two|three|four|five|six)\s*(?:people|persons?|adults?|guests?|of\s+us)?\b",
    r"\b(\d)\s*(?:people|persons?|adults?|guests?|tickets?)\b",
]
NONSTOP = r"\b(?:non-?\s?stop|direct)(?:\s+(?:flights?\s+)?only)?\b"
PER_NIGHT = r"\b(?:an?|per)\s+(?:night|person|head|seat|ticket)\b|\b(?:each|total)\b"
TIME_OF_DAY = r"\b(?:in\s+the\s+)?(?:early\s+)?(?:morning|afternoon|evening|night)\b"

# --- days -------------------------------------------------------------------------

MONTHS = {name.lower(): number for number, name in enumerate(calendar.month_abbr) if name}
MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
WEEKDAYS = {name.lower(): number for number, name in enumerate(calendar.day_name)}
A_WEEKDAY = rf"\b(?:on\s+)?(?:(?:this|next|coming)\s+)?({'|'.join(WEEKDAYS)})\b"
NTH = r"(\d{1,2})(?:st|nd|rd|th)?"
FROM = r"\b(?:on\s+|from\s+|between\s+)?"
TO = r"(?:\s*(?:-|–|\bto\b|\btill\b|\buntil\b|\bthrough\b)\s*|\s+and\s+)"
A_DAY = (
    r"(?:\d{4}-\d\d-\d\d|\d{1,2}/\d{1,2}(?:/\d{4}|/\d\d)?\b"
    rf"|{NTH}\s+(?:of\s+)?{MONTH}(?:\s+\d{{4}})?|{MONTH}\s+{NTH}\b(?:,?\s+\d{{4}})?)"
)
SAME_MONTH = rf"{FROM}{NTH}{TO}{NTH}\s+(?:of\s+)?{MONTH}(?:\s+(\d{{4}}))?"  # 14-18 feb
TWO_DAYS = rf"{FROM}(?P<first>{A_DAY}){TO}(?P<last>{A_DAY})"
ONE_DAY = rf"{FROM}(?P<first>{A_DAY})"
AND_BACK = rf"\b(?:and\s+)?(?:back|return(?:ing)?)\s+(?:on\s+)?(?P<last>{A_DAY})"
