"""Which structured affiliation parts the model filled are plausible: a gate shared by `front`
(clean the reply before it is checked) and `assemble` (the tags written into <aff>).

The model files whole affiliation lines into one field (1406.2661v1: "Université de Montréal\nMontréal,
QC H3C 3J7" as `country`; 1710.10903 "University of Cambridge" and 2610.35187 "Keio University" as
`country`). A misfiled part is blanked, never moved: the affiliation `text` keeps every printed word,
so nothing is lost; only the tag is not written. Rules, generic for every paper:

* a part is one printed piece: no line break;
* `country` is a country name (ISO 3166 names from pycountry 2026, plus common and native forms);
* `city` holds no digit (a digit means a postal code or street came with it);
* `postal_code` holds a digit.
"""
from __future__ import annotations

import re
import unicodedata

AFF_PARTS = ("institution", "department", "city", "postal_code", "country")

_COUNTRY_NAMES = (
    'Afghanistan',
    'Albania',
    'Algeria',
    'American Samoa',
    'Andorra',
    'Angola',
    'Anguilla',
    'Antarctica',
    'Antigua and Barbuda',
    'Arab Republic of Egypt',
    'Argentina',
    'Argentine Republic',
    'Armenia',
    'Aruba',
    'Australia',
    'Austria',
    'Azerbaijan',
    'Bahamas',
    'Bahrain',
    'Bangladesh',
    'Barbados',
    'Belarus',
    'Belgique',
    'Belgium',
    'België',
    'Belize',
    'Benin',
    'Bermuda',
    'Bhutan',
    'Bolivarian Republic of Venezuela',
    'Bolivia',
    'Bolivia, Plurinational State of',
    'Bonaire, Sint Eustatius and Saba',
    'Bosnia and Herzegovina',
    'Botswana',
    'Bouvet Island',
    'Brasil',
    'Brazil',
    'British Indian Ocean Territory',
    'British Virgin Islands',
    'Brunei Darussalam',
    'Bulgaria',
    'Burkina Faso',
    'Burma',
    'Burundi',
    'Cabo Verde',
    'Cambodia',
    'Cameroon',
    'Canada',
    'Cayman Islands',
    'Central African Republic',
    'Chad',
    'Chile',
    'China',
    'Christmas Island',
    'Cocos (Keeling) Islands',
    'Colombia',
    'Commonwealth of Dominica',
    'Commonwealth of the Bahamas',
    'Commonwealth of the Northern Mariana Islands',
    'Comoros',
    'Congo',
    'Congo, The Democratic Republic of the',
    'Cook Islands',
    'Costa Rica',
    'Croatia',
    'Cuba',
    'Curaçao',
    'Cyprus',
    'Czech Republic',
    'Czechia',
    "Côte d'Ivoire",
    'Danmark',
    "Democratic People's Republic of Korea",
    'Democratic Republic of Sao Tome and Principe',
    'Democratic Republic of Timor-Leste',
    'Democratic Socialist Republic of Sri Lanka',
    'Denmark',
    'Deutschland',
    'Djibouti',
    'Dominica',
    'Dominican Republic',
    'Eastern Republic of Uruguay',
    'Ecuador',
    'Egypt',
    'El Salvador',
    'England',
    'Equatorial Guinea',
    'Eritrea',
    'España',
    'Estonia',
    'Eswatini',
    'Ethiopia',
    'Falkland Islands (Malvinas)',
    'Faroe Islands',
    'Federal Democratic Republic of Ethiopia',
    'Federal Democratic Republic of Nepal',
    'Federal Republic of Germany',
    'Federal Republic of Nigeria',
    'Federal Republic of Somalia',
    'Federated States of Micronesia',
    'Federative Republic of Brazil',
    'Fiji',
    'Finland',
    'France',
    'French Guiana',
    'French Polynesia',
    'French Republic',
    'French Southern Territories',
    'Gabon',
    'Gabonese Republic',
    'Gambia',
    'Georgia',
    'Germany',
    'Ghana',
    'Gibraltar',
    'Grand Duchy of Luxembourg',
    'Great Britain',
    'Greece',
    'Greenland',
    'Grenada',
    'Guadeloupe',
    'Guam',
    'Guatemala',
    'Guernsey',
    'Guinea',
    'Guinea-Bissau',
    'Guyana',
    'Haiti',
    'Hashemite Kingdom of Jordan',
    'Heard Island and McDonald Islands',
    'Hellas',
    'Hellenic Republic',
    'Holland',
    'Holy See (Vatican City State)',
    'Honduras',
    'Hong Kong',
    'Hong Kong SAR',
    'Hong Kong Special Administrative Region of China',
    'Hungary',
    'Iceland',
    'Independent State of Papua New Guinea',
    'Independent State of Samoa',
    'India',
    'Indonesia',
    'Iran',
    'Iran, Islamic Republic of',
    'Iraq',
    'Ireland',
    'Islamic Republic of Afghanistan',
    'Islamic Republic of Iran',
    'Islamic Republic of Mauritania',
    'Islamic Republic of Pakistan',
    'Isle of Man',
    'Israel',
    'Italia',
    'Italian Republic',
    'Italy',
    'Ivory Coast',
    'Jamaica',
    'Japan',
    'Jersey',
    'Jordan',
    'KSA',
    'Kazakhstan',
    'Kenya',
    'Kingdom of Bahrain',
    'Kingdom of Belgium',
    'Kingdom of Bhutan',
    'Kingdom of Cambodia',
    'Kingdom of Denmark',
    'Kingdom of Eswatini',
    'Kingdom of Lesotho',
    'Kingdom of Morocco',
    'Kingdom of Norway',
    'Kingdom of Saudi Arabia',
    'Kingdom of Spain',
    'Kingdom of Sweden',
    'Kingdom of Thailand',
    'Kingdom of Tonga',
    'Kingdom of the Netherlands',
    'Kiribati',
    'Korea',
    "Korea, Democratic People's Republic of",
    'Korea, Republic of',
    'Kosovo',
    'Kuwait',
    'Kyrgyz Republic',
    'Kyrgyzstan',
    "Lao People's Democratic Republic",
    'Laos',
    'Latvia',
    'Lebanese Republic',
    'Lebanon',
    'Lesotho',
    'Liberia',
    'Libya',
    'Liechtenstein',
    'Lithuania',
    'Luxembourg',
    'Macao',
    'Macao Special Administrative Region of China',
    'Macau',
    'Macedonia',
    'Madagascar',
    'Magyarország',
    'Mainland China',
    'Malawi',
    'Malaysia',
    'Maldives',
    'Mali',
    'Malta',
    'Marshall Islands',
    'Martinique',
    'Mauritania',
    'Mauritius',
    'Mayotte',
    'Mexico',
    'Micronesia, Federated States of',
    'Moldova',
    'Moldova, Republic of',
    'Monaco',
    'Mongolia',
    'Montenegro',
    'Montserrat',
    'Morocco',
    'Mozambique',
    'Myanmar',
    'México',
    'Namibia',
    'Nauru',
    'Nederland',
    'Nepal',
    'Netherlands',
    'New Caledonia',
    'New Zealand',
    'Nicaragua',
    'Niger',
    'Nigeria',
    'Niue',
    'Norfolk Island',
    'Norge',
    'North Korea',
    'North Macedonia',
    'Northern Ireland',
    'Northern Mariana Islands',
    'Norway',
    'Oman',
    'P. R. China',
    'P.R. China',
    'PR China',
    'Pakistan',
    'Palau',
    'Palestine',
    'Palestine, State of',
    'Panama',
    'Panamá',
    'Papua New Guinea',
    'Paraguay',
    "People's Democratic Republic of Algeria",
    "People's Republic of Bangladesh",
    "People's Republic of China",
    'Peru',
    'Perú',
    'Philippines',
    'Pitcairn',
    'Plurinational State of Bolivia',
    'Poland',
    'Polska',
    'Portugal',
    'Portuguese Republic',
    'Principality of Andorra',
    'Principality of Liechtenstein',
    'Principality of Monaco',
    'Puerto Rico',
    'Qatar',
    'ROC',
    'Republic of Albania',
    'Republic of Angola',
    'Republic of Armenia',
    'Republic of Austria',
    'Republic of Azerbaijan',
    'Republic of Belarus',
    'Republic of Benin',
    'Republic of Bosnia and Herzegovina',
    'Republic of Botswana',
    'Republic of Bulgaria',
    'Republic of Burundi',
    'Republic of Cabo Verde',
    'Republic of Cameroon',
    'Republic of Chad',
    'Republic of Chile',
    'Republic of China',
    'Republic of Colombia',
    'Republic of Costa Rica',
    'Republic of Croatia',
    'Republic of Cuba',
    'Republic of Cyprus',
    "Republic of Côte d'Ivoire",
    'Republic of Djibouti',
    'Republic of Ecuador',
    'Republic of El Salvador',
    'Republic of Equatorial Guinea',
    'Republic of Estonia',
    'Republic of Fiji',
    'Republic of Finland',
    'Republic of Ghana',
    'Republic of Guatemala',
    'Republic of Guinea',
    'Republic of Guinea-Bissau',
    'Republic of Guyana',
    'Republic of Haiti',
    'Republic of Honduras',
    'Republic of Iceland',
    'Republic of India',
    'Republic of Indonesia',
    'Republic of Iraq',
    'Republic of Kazakhstan',
    'Republic of Kenya',
    'Republic of Kiribati',
    'Republic of Korea',
    'Republic of Latvia',
    'Republic of Liberia',
    'Republic of Lithuania',
    'Republic of Madagascar',
    'Republic of Malawi',
    'Republic of Maldives',
    'Republic of Mali',
    'Republic of Malta',
    'Republic of Mauritius',
    'Republic of Moldova',
    'Republic of Mozambique',
    'Republic of Myanmar',
    'Republic of Namibia',
    'Republic of Nauru',
    'Republic of Nicaragua',
    'Republic of North Macedonia',
    'Republic of Palau',
    'Republic of Panama',
    'Republic of Paraguay',
    'Republic of Peru',
    'Republic of Poland',
    'Republic of San Marino',
    'Republic of Senegal',
    'Republic of Serbia',
    'Republic of Seychelles',
    'Republic of Sierra Leone',
    'Republic of Singapore',
    'Republic of Slovenia',
    'Republic of South Africa',
    'Republic of South Sudan',
    'Republic of Suriname',
    'Republic of Tajikistan',
    'Republic of Trinidad and Tobago',
    'Republic of Tunisia',
    'Republic of Türkiye',
    'Republic of Uganda',
    'Republic of Uzbekistan',
    'Republic of Vanuatu',
    'Republic of Yemen',
    'Republic of Zambia',
    'Republic of Zimbabwe',
    'Republic of the Congo',
    'Republic of the Gambia',
    'Republic of the Marshall Islands',
    'Republic of the Niger',
    'Republic of the Philippines',
    'Republic of the Sudan',
    'Romania',
    'Russia',
    'Russian Federation',
    'Rwanda',
    'Rwandese Republic',
    'Réunion',
    'Saint Barthélemy',
    'Saint Helena, Ascension and Tristan da Cunha',
    'Saint Kitts and Nevis',
    'Saint Lucia',
    'Saint Martin (French part)',
    'Saint Pierre and Miquelon',
    'Saint Vincent and the Grenadines',
    'Samoa',
    'San Marino',
    'Sao Tome and Principe',
    'Saudi Arabia',
    'Schweiz',
    'Scotland',
    'Senegal',
    'Serbia',
    'Seychelles',
    'Sierra Leone',
    'Singapore',
    'Sint Maarten (Dutch part)',
    'Slovak Republic',
    'Slovakia',
    'Slovenia',
    'Socialist Republic of Viet Nam',
    'Solomon Islands',
    'Somalia',
    'South Africa',
    'South Georgia and the South Sandwich Islands',
    'South Korea',
    'South Sudan',
    'Spain',
    'Sri Lanka',
    'State of Israel',
    'State of Kuwait',
    'State of Qatar',
    'Sudan',
    'Suisse',
    'Sultanate of Oman',
    'Suomi',
    'Suriname',
    'Svalbard and Jan Mayen',
    'Sverige',
    'Svizzera',
    'Swaziland',
    'Sweden',
    'Swiss Confederation',
    'Switzerland',
    'Syria',
    'Syrian Arab Republic',
    'Taiwan',
    'Taiwan, Province of China',
    'Taiwan, R.O.C.',
    'Tajikistan',
    'Tanzania',
    'Tanzania, United Republic of',
    'Thailand',
    'The Netherlands',
    'Timor-Leste',
    'Togo',
    'Togolese Republic',
    'Tokelau',
    'Tonga',
    'Trinidad and Tobago',
    'Tunisia',
    'Turkey',
    'Turkmenistan',
    'Turks and Caicos Islands',
    'Tuvalu',
    'Türkiye',
    'Türkiye Cumhuriyeti',
    'U.A.E.',
    'U.K.',
    'U.S.',
    'U.S.A.',
    'UAE',
    'UK',
    'US',
    'USA',
    'Uganda',
    'Ukraine',
    'Union of the Comoros',
    'United Arab Emirates',
    'United Kingdom',
    'United Kingdom of Great Britain and Northern Ireland',
    'United Mexican States',
    'United Republic of Tanzania',
    'United States',
    'United States Minor Outlying Islands',
    'United States of America',
    'Uruguay',
    'Uzbekistan',
    'Vanuatu',
    'Vatican',
    'Vatican City',
    'Venezuela',
    'Venezuela, Bolivarian Republic of',
    'Viet Nam',
    'Vietnam',
    'Virgin Islands of the United States',
    'Virgin Islands, British',
    'Virgin Islands, U.S.',
    'Wales',
    'Wallis and Futuna',
    'Western Sahara',
    'Yemen',
    'Zambia',
    'Zimbabwe',
    'the State of Eritrea',
    'the State of Palestine',
    'Åland Islands',
    'Éire',
    'Österreich',
    'Česko',
    'Ελλάδα',
    'Россия',
    '中国',
    '日本',
    '한국',
)


def _key(text: str) -> str:
    t = unicodedata.normalize("NFKD", text)
    t = "".join(ch for ch in t if not unicodedata.combining(ch)).casefold()
    t = re.sub(r"[.\u2019']", "", t)
    t = re.sub(r"[^\w]+", " ", t).strip()
    return re.sub(r"^the ", "", t)


COUNTRY_KEYS = frozenset(_key(n) for n in _COUNTRY_NAMES)


def is_country(text: str) -> bool:
    return _key(text) in COUNTRY_KEYS


def misfiled_reason(part: str, value: str) -> str:
    """Why `value` cannot be the affiliation's `part`; "" when it can."""
    v = (value or "").strip()
    if not v:
        return ""
    if "\n" in v:
        return "it spans more than one printed line"
    if part == "country" and not is_country(v):
        return "it is not a country name"
    if part == "city" and re.search(r"\d", v):
        return "a city name holds no digit"
    if part == "postal_code" and not re.search(r"\d", v):
        return "a postal code holds a digit"
    return ""


def valid_parts(aff: dict) -> dict:
    """The affiliation dict with every misfiled structured part blanked."""
    aff = dict(aff)
    for part in AFF_PARTS:
        if misfiled_reason(part, aff.get(part) or ""):
            aff[part] = ""
    return aff


_WORD_RE = re.compile(r"\w+")
_SMALL_WORDS = {"and", "of", "the", "de", "du", "des", "la", "le", "di", "der", "und", "et", "y", "for"}


def _wset(text: str) -> set[str]:
    return {w.casefold() for w in _WORD_RE.findall(text or "")}


def unplaced_pieces(aff: dict) -> list[tuple[str, list[str]]]:
    """Printed pieces of the affiliation `text` that no structured part holds: (piece, missing words).

    A piece is a line or a comma/semicolon-separated stretch. It is held when the parts written
    inside it (or the part it sits in) cover all its words. Not asked for (they fit no part or need
    no tag): a piece with a digit (street, postal line), with "@", a short capital code ("QC", "CA"),
    or only small words. 1406.2661v1: "Université de Montréal" with only city "Montréal" -> missing
    ["Université"]."""
    parts = [(aff.get(p) or "").strip() for p in AFF_PARTS]
    parts = [p for p in parts if p]
    out = []
    for piece in re.split(r"[\n,;]", aff.get("text") or ""):
        piece = piece.strip()
        if not piece or re.search(r"\d|@", piece) or re.fullmatch(r"[A-Z]{1,3}\.?", piece):
            continue
        need = _wset(piece) - _SMALL_WORDS
        if not need:
            continue
        have = set()
        low = piece.casefold()
        for p in parts:
            if p.casefold() in low or low in p.casefold():
                have |= _wset(p)
        missing = [w for w in _WORD_RE.findall(piece) if w.casefold() in need - have]
        if missing:
            out.append((piece, missing))
    return out


# words that name an organisation (any language); used only to word the advice, never to fill a part
_ORG_WORDS = {"university", "universite", "universitat", "universidad", "universita", "universiteit",
              "universidade", "uniwersytet", "universitet", "institute", "institut", "instituto", "istituto",
              "college", "ecole", "academy", "academie", "akademie", "polytechnic", "politecnico", "hospital",
              "laboratory", "laboratories", "centre", "center", "foundation", "corporation", "inc", "ltd",
              "gmbh", "company", "observatory"}


def _where_to_put(piece: str) -> str:
    plain = unicodedata.normalize("NFKD", piece.lower()).encode("ascii", "ignore").decode()
    if set(re.findall(r"[a-z]+", plain)) & _ORG_WORDS:
        return (f"{piece!r} names an organisation: copy it into institution (or into department if it is a unit "
                f"inside another printed organisation), even when the same words also fill city")
    return (f"copy {piece!r} into the part it is: city if it is the city, department if it is a unit, institution "
            f"if it is an organisation (the same words may fill two parts, e.g. a city that is also in an "
            f"organisation's name)")


def placement_advice(aff: dict) -> list[str]:
    """The front check's "advice:" lines for one affiliation, from the reply as the model wrote it
    (before misfiled parts are blanked). An advice is asked about once; a reply that keeps its answer
    after it is accepted (src/llm.py), so this costs at most one more call, and misfiled parts are
    blanked either way."""
    aid = aff.get("id") or "affiliation"
    out = []
    for part in AFF_PARTS:
        why = misfiled_reason(part, aff.get(part) or "")
        if why:
            out.append(f"advice: affiliation {aid} {part} {aff.get(part)!r} cannot be the {part}: {why}; "
                       f"give each printed piece its own part (institution, department, city, postal_code, "
                       f"country), copied from text")
    for piece, missing in unplaced_pieces(valid_parts(aff)):
        out.append(f"advice: affiliation {aid}: {piece!r} is printed but {' '.join(missing)!r} is in no part; "
                   + _where_to_put(piece))
    return out
