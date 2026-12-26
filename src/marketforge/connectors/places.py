"""
Read a stored location: is it outside the UK, and which city does it belong to?

UK job boards such as Reed also carry jobs abroad and give one free-text place
with no country. Most UK towns are not in any list we hold, so a place is taken
as UK unless it is known to be elsewhere. Names shared with a UK town (Boston,
Perth, Washington, Wellington) are left out of the lists on purpose.
"""

from __future__ import annotations

import re

from marketforge.connectors.uk_location import _CITIES, _UK_COUNTRY, _names_uk_city

_COUNTRIES = (
    "usa|u\\.s\\.a?\\.?|united states|canada|mexico|brazil|argentina|chile|colombia|peru|"
    "ireland|republic of ireland|france|germany|spain|portugal|italy|netherlands|holland|belgium|"
    "luxembourg|switzerland|austria|denmark|sweden|norway|finland|iceland|poland|czechia|"
    "czech republic|slovakia|slovenia|hungary|romania|bulgaria|greece|cyprus|malta|croatia|serbia|"
    "bosnia|albania|north macedonia|estonia|latvia|lithuania|ukraine|moldova|belarus|russia|"
    "turkey|türkiye|israel|egypt|morocco|tunisia|nigeria|ghana|kenya|south africa|"
    "saudi arabia|united arab emirates|uae|qatar|kuwait|bahrain|oman|jordan|lebanon|"
    "india|pakistan|bangladesh|sri lanka|nepal|china|hong kong|taiwan|japan|south korea|singapore|"
    "malaysia|indonesia|thailand|vietnam|philippines|australia|new zealand"
)
_FOREIGN_CITIES = (
    "district of columbia|washington,? d\\.?c|new york|san francisco|los angeles|seattle|chicago|"
    "austin|toronto|vancouver|montreal|california|texas|florida|massachusetts|new jersey|"
    "dublin|cork|galway|limerick|paris|lyon|toulouse|marseille|saint-tropez|berlin|munich|münchen|"
    "hamburg|frankfurt|cologne|stuttgart|madrid|barcelona|valencia|malaga|málaga|lisbon|porto|"
    "rome|milan|turin|pisa|amsterdam|rotterdam|eindhoven|utrecht|brussels|antwerp|zurich|zürich|"
    "geneva|lausanne|basel|vienna|copenhagen|stockholm|gothenburg|malmö|oslo|helsinki|warsaw|"
    "krakow|kraków|wroclaw|wrocław|gdansk|prague|brno|bratislava|budapest|bucharest|cluj|sofia|"
    "athens|belgrade|zagreb|ljubljana|tallinn|riga|vilnius|kyiv|kiev|kharkiv|lviv|istanbul|"
    "tel aviv|dubai|abu dhabi|doha|riyadh|cairo|lagos|nairobi|cape town|johannesburg|"
    "bangalore|bengaluru|mumbai|delhi|hyderabad|chennai|pune|tokyo|seoul|shanghai|beijing|"
    "shenzhen|sydney|brisbane|auckland"
)
_FOREIGN = re.compile(
    rf"(?<!\w)(?<!northern )(?:{_COUNTRIES}|{_FOREIGN_CITIES})(?!\w)(?!\s+(?:road|street|house))",
    re.I,
)

# "EC1N2NS", "EC1N 2NS", or an outward code alone such as "M1".
_POSTCODE = re.compile(r"^([A-Z]{1,2})\d[A-Z\d]?(?:\s*\d[A-Z]{2})?$", re.I)

_LONDON_AREAS = (
    "E", "EC", "N", "NW", "SE", "SW", "W", "WC", "BR", "CR", "EN", "HA", "IG", "KT", "RM", "SM",
    "TW", "UB",
)  # fmt: skip
# Postcode area to its main town. Areas mostly inside Greater London say London.
_POSTCODE_AREAS = {
    **dict.fromkeys(_LONDON_AREAS, "London"),
    "AB": "Aberdeen", "AL": "St Albans", "B": "Birmingham", "BA": "Bath", "BB": "Blackburn",
    "BD": "Bradford", "BH": "Bournemouth", "BL": "Bolton", "BN": "Brighton", "BS": "Bristol",
    "BT": "Belfast", "CA": "Carlisle", "CB": "Cambridge", "CF": "Cardiff", "CH": "Chester",
    "CM": "Chelmsford", "CO": "Colchester", "CT": "Canterbury", "CV": "Coventry", "CW": "Crewe",
    "DA": "Dartford", "DD": "Dundee", "DE": "Derby", "DG": "Dumfries", "DH": "Durham",
    "DL": "Darlington", "DN": "Doncaster", "DT": "Dorchester", "DY": "Dudley", "EH": "Edinburgh",
    "EX": "Exeter", "FK": "Falkirk", "FY": "Blackpool", "G": "Glasgow", "GL": "Gloucester",
    "GU": "Guildford", "HD": "Huddersfield", "HG": "Harrogate", "HP": "Hemel Hempstead",
    "HR": "Hereford", "HU": "Hull", "HX": "Halifax", "IP": "Ipswich", "IV": "Inverness",
    "KA": "Kilmarnock", "KY": "Kirkcaldy", "L": "Liverpool", "LA": "Lancaster", "LE": "Leicester",
    "LL": "Llandudno", "LN": "Lincoln", "LS": "Leeds", "LU": "Luton", "M": "Manchester",
    "ME": "Medway", "MK": "Milton Keynes", "ML": "Motherwell", "NE": "Newcastle",
    "NG": "Nottingham", "NN": "Northampton", "NP": "Newport", "NR": "Norwich", "OL": "Oldham",
    "OX": "Oxford", "PA": "Paisley", "PE": "Peterborough", "PH": "Perth", "PL": "Plymouth",
    "PO": "Portsmouth", "PR": "Preston", "RG": "Reading", "RH": "Redhill", "S": "Sheffield",
    "SA": "Swansea", "SG": "Stevenage", "SK": "Stockport", "SL": "Slough", "SN": "Swindon",
    "SO": "Southampton", "SP": "Salisbury", "SR": "Sunderland", "SS": "Southend-on-Sea",
    "ST": "Stoke-on-Trent", "SY": "Shrewsbury", "TA": "Taunton", "TF": "Telford",
    "TN": "Tunbridge Wells", "TQ": "Torquay", "TR": "Truro", "TS": "Middlesbrough",
    "WA": "Warrington", "WD": "Watford", "WF": "Wakefield", "WN": "Wigan", "WR": "Worcester",
    "WS": "Walsall", "WV": "Wolverhampton", "YO": "York",
}  # fmt: skip

_LONDON_DISTRICTS = frozenset(
    {
        "barking", "barnet", "battersea", "bexley", "brent", "brentford", "brixton", "bromley",
        "camden", "canary wharf", "chiswick", "city of westminster", "croydon", "ealing", "enfield",
        "feltham", "fulham", "greenwich", "hackney", "hammersmith", "haringey", "harrow",
        "hounslow", "ilford", "islington", "kensington", "lambeth", "lewisham", "merton", "newham",
        "osterley", "paddington", "romford", "shoreditch", "south croydon", "southwark",
        "stratford", "sutton", "tower hamlets", "twickenham", "uxbridge", "wandsworth",
        "west drayton", "westminster", "wimbledon", "woolwich",
    }
)  # fmt: skip
_OTHER_NAMES = {
    "east london": "London",
    "greater manchester": "Manchester",
    "salford": "Manchester",
    "saltley": "Birmingham",
    "newcastle-upon-tyne": "Newcastle",
    "kingston upon hull": "Hull",
}
# Places larger than one city, so they cannot count towards one.
_NOT_A_CITY = re.compile(
    r"\((?:region|county)\)|\b(?:region|nationwide|home based|home working|hybrid|remote|emea|"
    r"europe|worldwide|anywhere|midlands|east anglia|humberside|merseyside|tyneside|tyne and wear|"
    r"county)\b|shire$|^(?:north|south|east|west)?\s*(?:north|south|east|west)?\s*"
    r"(?:west|east)?\s*(?:england|scotland|wales|yorkshire|sussex)$"
    r"|^(?:surrey|kent|essex|norfolk|suffolk|devon|dorset|cornwall|cumbria|somerset|uk|gb|"
    r"united kingdom|great britain|northern ireland|british isles)$",
    re.I,
)


_COUNTIES = "surrey|kent|essex|norfolk|suffolk|devon|dorset|cornwall|cumbria|somerset|sussex"
_UK_TOWN = re.compile(
    r"\b(?:"
    + "|".join(sorted({*_LONDON_DISTRICTS, *_OTHER_NAMES, *_POSTCODE_AREAS.values()}))
    + rf"|{_COUNTIES}|(?<!new )[a-z]+shire)\b",
    re.I,
)


def names_uk_place(location: str) -> bool:
    """True when a UK country, city, large town or county is named. Small towns are not known."""
    return bool(
        _UK_COUNTRY.search(location) or _names_uk_city(location) or _UK_TOWN.search(location)
    )


def is_outside_uk(location: str | None) -> bool:
    """True only when the place is known to be abroad. A UK option anywhere wins."""
    text = (location or "").strip()
    if not _FOREIGN.search(text):
        return False
    return not (_UK_COUNTRY.search(text) or _names_uk_city(text))


def is_known_city(name: str) -> bool:
    """True for a big UK city. Use it before searching for a name that someone typed."""
    return _names_uk_city(name) and not is_outside_uk(name)


def city_of(location: str | None) -> str | None:
    """The UK city to count a job under, or None for regions, remote and abroad."""
    text = re.sub(r"\s+", " ", location or "").strip()
    if not text or is_outside_uk(text):
        return None
    if postcode := _POSTCODE.match(text):
        return _POSTCODE_AREAS.get(postcode[1].upper())
    if _names_uk_city(text):
        return _first_listed_city(text)
    if _NOT_A_CITY.search(text.split(",")[0]):
        return None
    name = re.sub(r"[\s,]+(?:uk|united kingdom|england|scotland|wales)$", "", text, flags=re.I)
    name = name.split(",")[0].strip()
    if name.lower() in _LONDON_DISTRICTS:
        return "London"
    if name.lower() in _OTHER_NAMES:
        return _OTHER_NAMES[name.lower()]
    return name or None


def _first_listed_city(text: str) -> str | None:
    """The first big city named; "South West London" and "Hybrid - London" are London."""
    names = "|".join((*_CITIES, "reading", "bath"))
    found = re.search(rf"\b(?:{names})\b", text, re.I)
    return found[0].title() if found else None
