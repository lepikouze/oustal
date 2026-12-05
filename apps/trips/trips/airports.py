"""A small table of airports bundled with the app: IATA code → (city in French, city in English, ISO country, IANA
zone). It fills a flight's time zone from "ORY" or "LIS" (the times printed on a ticket are local to each airport).
France and Europe first, then the main hubs of the world; an unknown code only needs its zone typed by hand."""
from __future__ import annotations

_RAW = """
CDG|Paris Charles-de-Gaulle|Paris Charles de Gaulle|FR|Europe/Paris
ORY|Paris Orly|Paris Orly|FR|Europe/Paris
BVA|Beauvais|Beauvais|FR|Europe/Paris
LYS|Lyon|Lyon|FR|Europe/Paris
MRS|Marseille|Marseille|FR|Europe/Paris
NCE|Nice|Nice|FR|Europe/Paris
TLS|Toulouse|Toulouse|FR|Europe/Paris
BOD|Bordeaux|Bordeaux|FR|Europe/Paris
NTE|Nantes|Nantes|FR|Europe/Paris
MPL|Montpellier|Montpellier|FR|Europe/Paris
BSL|Bâle-Mulhouse|Basel-Mulhouse|FR|Europe/Paris
SXB|Strasbourg|Strasbourg|FR|Europe/Paris
LIL|Lille|Lille|FR|Europe/Paris
RNS|Rennes|Rennes|FR|Europe/Paris
BES|Brest|Brest|FR|Europe/Paris
BIQ|Biarritz|Biarritz|FR|Europe/Paris
PUF|Pau|Pau|FR|Europe/Paris
FNI|Nîmes|Nîmes|FR|Europe/Paris
PGF|Perpignan|Perpignan|FR|Europe/Paris
CCF|Carcassonne|Carcassonne|FR|Europe/Paris
RDZ|Rodez|Rodez|FR|Europe/Paris
BZR|Béziers|Béziers|FR|Europe/Paris
CFE|Clermont-Ferrand|Clermont-Ferrand|FR|Europe/Paris
GNB|Grenoble|Grenoble|FR|Europe/Paris
CMF|Chambéry|Chambéry|FR|Europe/Paris
AJA|Ajaccio|Ajaccio|FR|Europe/Paris
BIA|Bastia|Bastia|FR|Europe/Paris
FSC|Figari|Figari|FR|Europe/Paris
CLY|Calvi|Calvi|FR|Europe/Paris
TLN|Toulon-Hyères|Toulon-Hyères|FR|Europe/Paris
LRH|La Rochelle|La Rochelle|FR|Europe/Paris
EGC|Bergerac|Bergerac|FR|Europe/Paris
LIG|Limoges|Limoges|FR|Europe/Paris
PTP|Pointe-à-Pitre|Pointe-à-Pitre|GP|America/Guadeloupe
FDF|Fort-de-France|Fort-de-France|MQ|America/Martinique
RUN|La Réunion|Réunion|RE|Indian/Reunion
CAY|Cayenne|Cayenne|GF|America/Cayenne
PPT|Papeete|Papeete|PF|Pacific/Tahiti
NOU|Nouméa|Nouméa|NC|Pacific/Noumea
DZA|Mayotte|Mayotte|YT|Indian/Mayotte
SPM|Saint-Pierre|Saint-Pierre|PM|America/Miquelon
LHR|Londres Heathrow|London Heathrow|GB|Europe/London
LGW|Londres Gatwick|London Gatwick|GB|Europe/London
STN|Londres Stansted|London Stansted|GB|Europe/London
LTN|Londres Luton|London Luton|GB|Europe/London
LCY|Londres City|London City|GB|Europe/London
MAN|Manchester|Manchester|GB|Europe/London
EDI|Édimbourg|Edinburgh|GB|Europe/London
GLA|Glasgow|Glasgow|GB|Europe/London
BRS|Bristol|Bristol|GB|Europe/London
BHX|Birmingham|Birmingham|GB|Europe/London
DUB|Dublin|Dublin|IE|Europe/Dublin
ORK|Cork|Cork|IE|Europe/Dublin
LIS|Lisbonne|Lisbon|PT|Europe/Lisbon
OPO|Porto|Porto|PT|Europe/Lisbon
FAO|Faro|Faro|PT|Europe/Lisbon
FNC|Madère Funchal|Madeira Funchal|PT|Atlantic/Madeira
PDL|Açores Ponta Delgada|Azores Ponta Delgada|PT|Atlantic/Azores
MAD|Madrid|Madrid|ES|Europe/Madrid
BCN|Barcelone|Barcelona|ES|Europe/Madrid
PMI|Palma de Majorque|Palma de Mallorca|ES|Europe/Madrid
IBZ|Ibiza|Ibiza|ES|Europe/Madrid
MAH|Minorque|Menorca|ES|Europe/Madrid
AGP|Malaga|Malaga|ES|Europe/Madrid
SVQ|Séville|Seville|ES|Europe/Madrid
VLC|Valence|Valencia|ES|Europe/Madrid
ALC|Alicante|Alicante|ES|Europe/Madrid
BIO|Bilbao|Bilbao|ES|Europe/Madrid
GRX|Grenade|Granada|ES|Europe/Madrid
SCQ|Saint-Jacques-de-Compostelle|Santiago de Compostela|ES|Europe/Madrid
TFS|Tenerife Sud|Tenerife South|ES|Atlantic/Canary
TFN|Tenerife Nord|Tenerife North|ES|Atlantic/Canary
LPA|Grande Canarie|Gran Canaria|ES|Atlantic/Canary
ACE|Lanzarote|Lanzarote|ES|Atlantic/Canary
FUE|Fuerteventura|Fuerteventura|ES|Atlantic/Canary
FCO|Rome Fiumicino|Rome Fiumicino|IT|Europe/Rome
CIA|Rome Ciampino|Rome Ciampino|IT|Europe/Rome
MXP|Milan Malpensa|Milan Malpensa|IT|Europe/Rome
LIN|Milan Linate|Milan Linate|IT|Europe/Rome
BGY|Bergame|Bergamo|IT|Europe/Rome
VCE|Venise|Venice|IT|Europe/Rome
TSF|Trévise|Treviso|IT|Europe/Rome
NAP|Naples|Naples|IT|Europe/Rome
FLR|Florence|Florence|IT|Europe/Rome
PSA|Pise|Pisa|IT|Europe/Rome
BLQ|Bologne|Bologna|IT|Europe/Rome
TRN|Turin|Turin|IT|Europe/Rome
GOA|Gênes|Genoa|IT|Europe/Rome
CTA|Catane|Catania|IT|Europe/Rome
PMO|Palerme|Palermo|IT|Europe/Rome
BRI|Bari|Bari|IT|Europe/Rome
CAG|Cagliari|Cagliari|IT|Europe/Rome
OLB|Olbia|Olbia|IT|Europe/Rome
AHO|Alghero|Alghero|IT|Europe/Rome
BRU|Bruxelles|Brussels|BE|Europe/Brussels
CRL|Charleroi|Charleroi|BE|Europe/Brussels
LUX|Luxembourg|Luxembourg|LU|Europe/Luxembourg
AMS|Amsterdam|Amsterdam|NL|Europe/Amsterdam
EIN|Eindhoven|Eindhoven|NL|Europe/Amsterdam
RTM|Rotterdam|Rotterdam|NL|Europe/Amsterdam
GVA|Genève|Geneva|CH|Europe/Zurich
ZRH|Zurich|Zurich|CH|Europe/Zurich
FRA|Francfort|Frankfurt|DE|Europe/Berlin
MUC|Munich|Munich|DE|Europe/Berlin
BER|Berlin|Berlin|DE|Europe/Berlin
HAM|Hambourg|Hamburg|DE|Europe/Berlin
DUS|Düsseldorf|Düsseldorf|DE|Europe/Berlin
CGN|Cologne-Bonn|Cologne Bonn|DE|Europe/Berlin
STR|Stuttgart|Stuttgart|DE|Europe/Berlin
VIE|Vienne|Vienna|AT|Europe/Vienna
SZG|Salzbourg|Salzburg|AT|Europe/Vienna
INN|Innsbruck|Innsbruck|AT|Europe/Vienna
CPH|Copenhague|Copenhagen|DK|Europe/Copenhagen
ARN|Stockholm Arlanda|Stockholm Arlanda|SE|Europe/Stockholm
GOT|Göteborg|Gothenburg|SE|Europe/Stockholm
OSL|Oslo|Oslo|NO|Europe/Oslo
BGO|Bergen|Bergen|NO|Europe/Oslo
TOS|Tromsø|Tromsø|NO|Europe/Oslo
HEL|Helsinki|Helsinki|FI|Europe/Helsinki
RVN|Rovaniemi|Rovaniemi|FI|Europe/Helsinki
KEF|Reykjavik Keflavík|Reykjavik Keflavík|IS|Atlantic/Reykjavik
WAW|Varsovie|Warsaw|PL|Europe/Warsaw
KRK|Cracovie|Krakow|PL|Europe/Warsaw
GDN|Gdańsk|Gdańsk|PL|Europe/Warsaw
PRG|Prague|Prague|CZ|Europe/Prague
BUD|Budapest|Budapest|HU|Europe/Budapest
BTS|Bratislava|Bratislava|SK|Europe/Bratislava
LJU|Ljubljana|Ljubljana|SI|Europe/Ljubljana
ZAG|Zagreb|Zagreb|HR|Europe/Zagreb
SPU|Split|Split|HR|Europe/Zagreb
DBV|Dubrovnik|Dubrovnik|HR|Europe/Zagreb
BEG|Belgrade|Belgrade|RS|Europe/Belgrade
TIV|Tivat|Tivat|ME|Europe/Podgorica
TIA|Tirana|Tirana|AL|Europe/Tirane
OTP|Bucarest|Bucharest|RO|Europe/Bucharest
SOF|Sofia|Sofia|BG|Europe/Sofia
ATH|Athènes|Athens|GR|Europe/Athens
SKG|Thessalonique|Thessaloniki|GR|Europe/Athens
HER|Héraklion|Heraklion|GR|Europe/Athens
CHQ|La Canée|Chania|GR|Europe/Athens
JTR|Santorin|Santorini|GR|Europe/Athens
JMK|Mykonos|Mykonos|GR|Europe/Athens
RHO|Rhodes|Rhodes|GR|Europe/Athens
CFU|Corfou|Corfu|GR|Europe/Athens
LCA|Larnaca|Larnaca|CY|Asia/Nicosia
MLA|Malte|Malta|MT|Europe/Malta
IST|Istanbul|Istanbul|TR|Europe/Istanbul
SAW|Istanbul Sabiha Gökçen|Istanbul Sabiha Gökçen|TR|Europe/Istanbul
AYT|Antalya|Antalya|TR|Europe/Istanbul
RIX|Riga|Riga|LV|Europe/Riga
TLL|Tallinn|Tallinn|EE|Europe/Tallinn
VNO|Vilnius|Vilnius|LT|Europe/Vilnius
KBP|Kyiv Boryspil|Kyiv Boryspil|UA|Europe/Kyiv
CMN|Casablanca|Casablanca|MA|Africa/Casablanca
RAK|Marrakech|Marrakesh|MA|Africa/Casablanca
AGA|Agadir|Agadir|MA|Africa/Casablanca
FEZ|Fès|Fez|MA|Africa/Casablanca
TNG|Tanger|Tangier|MA|Africa/Casablanca
TUN|Tunis|Tunis|TN|Africa/Tunis
DJE|Djerba|Djerba|TN|Africa/Tunis
MIR|Monastir|Monastir|TN|Africa/Tunis
ALG|Alger|Algiers|DZ|Africa/Algiers
ORN|Oran|Oran|DZ|Africa/Algiers
CAI|Le Caire|Cairo|EG|Africa/Cairo
HRG|Hurghada|Hurghada|EG|Africa/Cairo
SSH|Charm el-Cheikh|Sharm El Sheikh|EG|Africa/Cairo
DSS|Dakar|Dakar|SN|Africa/Dakar
ABJ|Abidjan|Abidjan|CI|Africa/Abidjan
NBO|Nairobi|Nairobi|KE|Africa/Nairobi
ADD|Addis-Abeba|Addis Ababa|ET|Africa/Addis_Ababa
JNB|Johannesbourg|Johannesburg|ZA|Africa/Johannesburg
CPT|Le Cap|Cape Town|ZA|Africa/Johannesburg
MRU|Maurice|Mauritius|MU|Indian/Mauritius
SEZ|Seychelles|Seychelles|SC|Indian/Mahe
TNR|Antananarivo|Antananarivo|MG|Indian/Antananarivo
ZNZ|Zanzibar|Zanzibar|TZ|Africa/Dar_es_Salaam
DXB|Dubaï|Dubai|AE|Asia/Dubai
AUH|Abou Dabi|Abu Dhabi|AE|Asia/Dubai
DOH|Doha|Doha|QA|Asia/Qatar
TLV|Tel Aviv|Tel Aviv|IL|Asia/Jerusalem
AMM|Amman|Amman|JO|Asia/Amman
BEY|Beyrouth|Beirut|LB|Asia/Beirut
MCT|Mascate|Muscat|OM|Asia/Muscat
RUH|Riyad|Riyadh|SA|Asia/Riyadh
JED|Djeddah|Jeddah|SA|Asia/Riyadh
DEL|Delhi|Delhi|IN|Asia/Kolkata
BOM|Bombay|Mumbai|IN|Asia/Kolkata
BLR|Bangalore|Bengaluru|IN|Asia/Kolkata
MLE|Malé (Maldives)|Malé (Maldives)|MV|Indian/Maldives
CMB|Colombo|Colombo|LK|Asia/Colombo
KTM|Katmandou|Kathmandu|NP|Asia/Kathmandu
BKK|Bangkok Suvarnabhumi|Bangkok Suvarnabhumi|TH|Asia/Bangkok
DMK|Bangkok Don Mueang|Bangkok Don Mueang|TH|Asia/Bangkok
HKT|Phuket|Phuket|TH|Asia/Bangkok
CNX|Chiang Mai|Chiang Mai|TH|Asia/Bangkok
SGN|Hô Chi Minh-Ville|Ho Chi Minh City|VN|Asia/Ho_Chi_Minh
HAN|Hanoï|Hanoi|VN|Asia/Ho_Chi_Minh
DAD|Da Nang|Da Nang|VN|Asia/Ho_Chi_Minh
PNH|Phnom Penh|Phnom Penh|KH|Asia/Phnom_Penh
REP|Siem Reap|Siem Reap|KH|Asia/Phnom_Penh
SIN|Singapour|Singapore|SG|Asia/Singapore
KUL|Kuala Lumpur|Kuala Lumpur|MY|Asia/Kuala_Lumpur
CGK|Jakarta|Jakarta|ID|Asia/Jakarta
DPS|Bali Denpasar|Bali Denpasar|ID|Asia/Makassar
MNL|Manille|Manila|PH|Asia/Manila
HKG|Hong Kong|Hong Kong|HK|Asia/Hong_Kong
TPE|Taipei|Taipei|TW|Asia/Taipei
PEK|Pékin Capitale|Beijing Capital|CN|Asia/Shanghai
PKX|Pékin Daxing|Beijing Daxing|CN|Asia/Shanghai
PVG|Shanghai Pudong|Shanghai Pudong|CN|Asia/Shanghai
CAN|Canton|Guangzhou|CN|Asia/Shanghai
ICN|Séoul Incheon|Seoul Incheon|KR|Asia/Seoul
HND|Tokyo Haneda|Tokyo Haneda|JP|Asia/Tokyo
NRT|Tokyo Narita|Tokyo Narita|JP|Asia/Tokyo
KIX|Osaka Kansai|Osaka Kansai|JP|Asia/Tokyo
SYD|Sydney|Sydney|AU|Australia/Sydney
MEL|Melbourne|Melbourne|AU|Australia/Melbourne
BNE|Brisbane|Brisbane|AU|Australia/Brisbane
PER|Perth|Perth|AU|Australia/Perth
AKL|Auckland|Auckland|NZ|Pacific/Auckland
JFK|New York JFK|New York JFK|US|America/New_York
EWR|New York Newark|New York Newark|US|America/New_York
LGA|New York LaGuardia|New York LaGuardia|US|America/New_York
BOS|Boston|Boston|US|America/New_York
IAD|Washington Dulles|Washington Dulles|US|America/New_York
MIA|Miami|Miami|US|America/New_York
MCO|Orlando|Orlando|US|America/New_York
ATL|Atlanta|Atlanta|US|America/New_York
ORD|Chicago O'Hare|Chicago O'Hare|US|America/Chicago
DFW|Dallas Fort Worth|Dallas Fort Worth|US|America/Chicago
IAH|Houston|Houston|US|America/Chicago
MSY|La Nouvelle-Orléans|New Orleans|US|America/Chicago
DEN|Denver|Denver|US|America/Denver
PHX|Phoenix|Phoenix|US|America/Phoenix
LAS|Las Vegas|Las Vegas|US|America/Los_Angeles
LAX|Los Angeles|Los Angeles|US|America/Los_Angeles
SFO|San Francisco|San Francisco|US|America/Los_Angeles
SEA|Seattle|Seattle|US|America/Los_Angeles
HNL|Honolulu|Honolulu|US|Pacific/Honolulu
YUL|Montréal|Montreal|CA|America/Toronto
YQB|Québec|Quebec City|CA|America/Toronto
YYZ|Toronto|Toronto|CA|America/Toronto
YVR|Vancouver|Vancouver|CA|America/Vancouver
MEX|Mexico|Mexico City|MX|America/Mexico_City
CUN|Cancún|Cancún|MX|America/Cancun
HAV|La Havane|Havana|CU|America/Havana
PUJ|Punta Cana|Punta Cana|DO|America/Santo_Domingo
SJO|San José (Costa Rica)|San José (Costa Rica)|CR|America/Costa_Rica
BOG|Bogotá|Bogotá|CO|America/Bogota
LIM|Lima|Lima|PE|America/Lima
GRU|São Paulo|São Paulo|BR|America/Sao_Paulo
GIG|Rio de Janeiro|Rio de Janeiro|BR|America/Sao_Paulo
EZE|Buenos Aires|Buenos Aires|AR|America/Argentina/Buenos_Aires
SCL|Santiago du Chili|Santiago de Chile|CL|America/Santiago
"""

AIRPORTS: dict[str, tuple[str, str, str, str]] = {}
for _line in _RAW.strip().splitlines():
    _code, _fr, _en, _country, _tz = _line.split("|")
    AIRPORTS[_code] = (_fr, _en, _country, _tz)


def get(code):
    """(city fr, city en, country, zone) of an IATA code, or None."""
    return AIRPORTS.get(str(code or "").strip().upper())


def zone_of(code) -> str:
    a = get(code)
    return a[3] if a else ""


def city(code, lang="fr") -> str:
    a = get(code)
    return (a[0] if lang == "fr" else a[1]) if a else ""


def guess_zone(place: str) -> str:
    """The zone of a city or an airport named in free text ("Lisbonne", "lisbon", "LIS"), "" when unknown: the new
    trip dialog proposes the destination's zone with it."""
    from .text import fold
    p = fold(place).strip()
    if not p:
        return ""
    if len(p) == 3 and p.upper() in AIRPORTS:
        return AIRPORTS[p.upper()][3]
    for fr, en, _c, tz in AIRPORTS.values():
        for name in (fr, en):
            n = fold(name)
            if n == p or n.split(" ")[0] == p or (len(p) >= 4 and n.startswith(p)):
                return tz
    return ""
