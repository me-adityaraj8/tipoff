"""City names and the airport codes that flight searches need."""

import re

from tipoff.models import Problem

AIRPORTS = {
    # India
    "Agartala": "IXA", "Ahmedabad": "AMD", "Amritsar": "ATQ", "Ayodhya": "AYJ", "Bagdogra": "IXB",
    "Bengaluru": "BLR", "Bhopal": "BHO", "Bhubaneswar": "BBI", "Chandigarh": "IXC", "Chennai": "MAA",
    "Coimbatore": "CJB", "Dehradun": "DED", "Delhi": "DEL", "Dibrugarh": "DIB", "Gaya": "GAY",
    "Goa": "GOI,GOX", "Gorakhpur": "GOP", "Guwahati": "GAU", "Hubli": "HBX", "Hyderabad": "HYD",
    "Imphal": "IMF", "Indore": "IDR", "Jabalpur": "JLR", "Jaipur": "JAI", "Jammu": "IXJ",
    "Jodhpur": "JDH", "Kannur": "CNN", "Kochi": "COK", "Kolkata": "CCU", "Kozhikode": "CCJ",
    "Leh": "IXL", "Lucknow": "LKO", "Madurai": "IXM", "Mangaluru": "IXE", "Mumbai": "BOM,NMI",
    "Nagpur": "NAG", "Patna": "PAT", "Port Blair": "IXZ", "Pune": "PNQ", "Raipur": "RPR",
    "Rajkot": "HSR", "Ranchi": "IXR", "Srinagar": "SXR", "Surat": "STV", "Thiruvananthapuram": "TRV",
    "Tiruchirappalli": "TRZ", "Tirupati": "TIR", "Udaipur": "UDR", "Vadodara": "BDQ",
    "Varanasi": "VNS", "Vijayawada": "VGA", "Visakhapatnam": "VTZ",
    # Often visited from India
    "Abu Dhabi": "AUH", "Amsterdam": "AMS", "Bali": "DPS", "Bangkok": "BKK,DMK", "Colombo": "CMB",
    "Dhaka": "DAC", "Doha": "DOH", "Dubai": "DXB,DWC", "Frankfurt": "FRA", "Hanoi": "HAN",
    "Ho Chi Minh City": "SGN", "Hong Kong": "HKG", "Istanbul": "IST,SAW", "Kathmandu": "KTM",
    "Kuala Lumpur": "KUL", "London": "LHR,LGW,STN,LTN,LCY", "Male": "MLE", "Melbourne": "MEL",
    "New York": "JFK,EWR,LGA", "Paris": "CDG,ORY", "Phuket": "HKT", "San Francisco": "SFO",
    "Singapore": "SIN", "Sydney": "SYD", "Tokyo": "HND,NRT", "Toronto": "YYZ",
}  # fmt: skip

OTHER_NAMES = {
    "bangalore": "Bengaluru", "banglore": "Bengaluru", "bombay": "Mumbai", "calcutta": "Kolkata",
    "calicut": "Kozhikode", "cochin": "Kochi", "madras": "Chennai", "mangalore": "Mangaluru",
    "maldives": "Male", "new delhi": "Delhi", "siliguri": "Bagdogra", "trichy": "Tiruchirappalli",
    "trivandrum": "Thiruvananthapuram", "vizag": "Visakhapatnam",
}  # fmt: skip

_CITIES = {city.lower(): city for city in AIRPORTS} | OTHER_NAMES
_CITY_AT = {code: city for city, codes in AIRPORTS.items() for code in codes.split(",")}


def city_of(words: str) -> str:
    """The usual name of a city or airport code. Anything unknown comes back as it was."""
    words = " ".join(words.split())
    return _CITIES.get(words.lower()) or _CITY_AT.get(words.upper()) or words


def city_in(text: str) -> str:
    """The first city we know that this text names, as it is written there."""
    names = "|".join(re.escape(name) for name in sorted(_CITIES, key=len, reverse=True))
    found = re.search(rf"\b(?:{names})\b", text, re.I)
    return found[0] if found else ""


def airport_codes(words: str) -> str:
    """Every airport of a city, such as GOI,GOX for Goa. A code stays just that airport."""
    words = " ".join(words.split())
    if city := _CITIES.get(words.lower()):
        return AIRPORTS[city]
    if re.fullmatch(r"[A-Za-z]{3}(,[A-Za-z]{3})*", words):
        return words.upper()
    raise Problem(f"I don't know the airport of “{words}”. Use its three-letter code, such as DEL for Delhi.")
