"""Ingredient lines, in French and English: free text ("200 g de farine", "2 c. à soupe d'huile d'olive", "1 pincée de
sel", "3 œufs", "½ citron", "1 1/2 cups flour, sifted") read into quantity (or a range), unit, food and note, the
original line kept; quantities scaled and written with nice fractions; identical foods merged with the conversions
that are safe (g / kg, ml / cl / dl / l, teaspoon / tablespoon). Pure functions, no database."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# --- Text helpers -------------------------------------------------------------------------------------------------------

def fold(text: str) -> str:
    """Lower case without accents; œ / æ spelled out (searches, keys)."""
    text = (text or "").lower().replace("œ", "oe").replace("æ", "ae").replace("’", "'").replace("ʼ", "'")
    return "".join(ch for ch in unicodedata.normalize("NFD", text) if unicodedata.category(ch) != "Mn")


def fold1(text: str) -> str:
    """Like :func:`fold`, one character for one (positions stay the same as in the original text)."""
    out = []
    for ch in (text or "").lower():
        base = "".join(c for c in unicodedata.normalize("NFD", ch) if unicodedata.category(c) != "Mn")
        out.append({"œ": "o", "æ": "a", "’": "'", "ʼ": "'"}.get(ch, base[:1] if len(base) >= 1 else ch))
    return "".join(out)


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


_STOP = {"de", "d", "du", "des", "la", "le", "les", "l", "un", "une", "of", "the", "a", "an", "some", "quelques"}


def _singular(word: str) -> str:
    if len(word) <= 3:
        return word
    if word.endswith(("eaux", "aux", "eux", "oux")):
        return word[:-1]
    if word.endswith("oes"):
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def food_key(food: str) -> str:
    """The key that makes two foods the same: no accents, case, punctuation, articles or plural ("Œufs" = "oeuf",
    "pommes de terre" = "pomme de terre")."""
    words = re.split(r"[^a-z0-9]+", fold(food))
    words = [w for w in words if w]
    while words and words[0] in _STOP:
        words = words[1:]
    return " ".join(_singular(w) for w in words)


# --- Units ----------------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Unit:
    code: str
    dim: str            # "mass", "volume", "spoon", or "" (merges only with itself)
    factor: float       # to the dimension's base (g, ml, teaspoon)
    fr: tuple           # (singular, plural)
    en: tuple
    abbr: bool = False  # written the same in the plural, no "de" elision question


UNITS = {u.code: u for u in [
    Unit("mg", "mass", 0.001, ("mg", "mg"), ("mg", "mg"), True),
    Unit("g", "mass", 1, ("g", "g"), ("g", "g"), True),
    Unit("kg", "mass", 1000, ("kg", "kg"), ("kg", "kg"), True),
    Unit("ml", "volume", 1, ("ml", "ml"), ("ml", "ml"), True),
    Unit("cl", "volume", 10, ("cl", "cl"), ("cl", "cl"), True),
    Unit("dl", "volume", 100, ("dl", "dl"), ("dl", "dl"), True),
    Unit("l", "volume", 1000, ("l", "l"), ("l", "l"), True),
    Unit("tsp", "spoon", 1, ("c. à café", "c. à café"), ("tsp", "tsp"), True),
    Unit("tbsp", "spoon", 3, ("c. à soupe", "c. à soupe"), ("tbsp", "tbsp"), True),
    Unit("oz", "", 1, ("oz", "oz"), ("oz", "oz"), True),
    Unit("lb", "", 1, ("lb", "lb"), ("lb", "lb"), True),
    Unit("cup", "", 1, ("tasse", "tasses"), ("cup", "cups")),
    Unit("pinch", "", 1, ("pincée", "pincées"), ("pinch", "pinches")),
    Unit("clove", "", 1, ("gousse", "gousses"), ("clove", "cloves")),
    Unit("can", "", 1, ("boîte", "boîtes"), ("can", "cans")),
    Unit("slice", "", 1, ("tranche", "tranches"), ("slice", "slices")),
    Unit("bunch", "", 1, ("botte", "bottes"), ("bunch", "bunches")),
    Unit("sprig", "", 1, ("brin", "brins"), ("sprig", "sprigs")),
    Unit("branch", "", 1, ("branche", "branches"), ("stalk", "stalks")),
    Unit("leaf", "", 1, ("feuille", "feuilles"), ("leaf", "leaves")),
    Unit("sachet", "", 1, ("sachet", "sachets"), ("packet", "packets")),
    Unit("pack", "", 1, ("paquet", "paquets"), ("pack", "packs")),
    Unit("jar", "", 1, ("pot", "pots"), ("jar", "jars")),
    Unit("brick", "", 1, ("brique", "briques"), ("carton", "cartons")),
    Unit("glass", "", 1, ("verre", "verres"), ("glass", "glasses")),
    Unit("handful", "", 1, ("poignée", "poignées"), ("handful", "handfuls")),
    Unit("piece", "", 1, ("morceau", "morceaux"), ("piece", "pieces")),
    Unit("pc", "", 1, ("pièce", "pièces"), ("piece", "pieces")),
    Unit("knob", "", 1, ("noix", "noix"), ("knob", "knobs")),
    Unit("hazel", "", 1, ("noisette", "noisettes"), ("small knob", "small knobs")),
    Unit("drizzle", "", 1, ("filet", "filets"), ("drizzle", "drizzles")),
    Unit("stick", "", 1, ("bâton", "bâtons"), ("stick", "sticks")),
    Unit("cube", "", 1, ("cube", "cubes"), ("cube", "cubes")),
    Unit("square", "", 1, ("carré", "carrés"), ("square", "squares")),
    Unit("bowl", "", 1, ("bol", "bols"), ("bowl", "bowls")),
    Unit("dash", "", 1, ("trait", "traits"), ("dash", "dashes")),
    Unit("drop", "", 1, ("goutte", "gouttes"), ("drop", "drops")),
    Unit("tablet", "", 1, ("tablette", "tablettes"), ("bar", "bars")),
]}

# Folded spellings of each unit ("." and spaces are optional where it is safe). Longest first when matching.
_ALIASES = {
    "tbsp": [r"c(?:uil(?:l(?:iere|ere|eree)s?|\.?)?)?\.?\s*(?:a|de)\.?\s*s(?:oupe|\.)?", r"c\.?\s*s\.?", r"cas", r"c/s",
             r"grandes?\s+cuill(?:iere|ere|eree)s?", r"tablespoons?", r"tbsps?\.?", r"tbs\.?", r"tbl\.?"],
    "tsp": [r"c(?:uil(?:l(?:iere|ere|eree)s?|\.?)?)?\.?\s*(?:a|de)\.?\s*(?:c(?:afe|\.)?|the)", r"c\.?\s*c\.?", r"cac", r"c/c",
            r"petites?\s+cuill(?:iere|ere|eree)s?", r"teaspoons?", r"tsps?\.?"],
    "mg": [r"mg", r"milligrammes?"],
    "kg": [r"kg", r"kilos?", r"kilogrammes?", r"kilograms?"],
    "g": [r"g", r"gr\.?", r"grammes?", r"grams?"],
    "ml": [r"ml", r"millilitres?", r"milliliters?"],
    "cl": [r"cl", r"centilitres?", r"centiliters?"],
    "dl": [r"dl", r"decilitres?", r"deciliters?"],
    "l": [r"l", r"litres?", r"liters?", r"lt"],
    "oz": [r"oz\.?", r"ounces?"],
    "lb": [r"lbs?\.?", r"pounds?"],
    "cup": [r"cups?", r"tasses?"],
    "pinch": [r"pincees?", r"pinch(?:es)?"],
    "clove": [r"gousses?", r"cloves?"],
    "can": [r"boites?", r"cans?", r"tins?"],
    "slice": [r"tranches?", r"slices?"],
    "bunch": [r"bottes?", r"bouquets?", r"bunch(?:es)?"],
    "sprig": [r"brins?", r"sprigs?"],
    "branch": [r"branches?", r"stalks?"],
    "leaf": [r"feuilles?", r"leaf", r"leaves"],
    "sachet": [r"sachets?", r"packets?", r"envelopes?"],
    "pack": [r"paquets?", r"packages?", r"packs?"],
    "jar": [r"pots?", r"bocal", r"bocaux", r"jars?"],
    "brick": [r"briques?", r"cartons?"],
    "glass": [r"verres?", r"glass(?:es)?"],
    "handful": [r"poignees?", r"handfuls?"],
    "piece": [r"morceaux?"],
    "pc": [r"pieces?", r"pcs?\.?"],
    "stick": [r"batons?", r"sticks?"],
    "cube": [r"cubes?"],
    "square": [r"carres?", r"squares?"],
    "bowl": [r"bols?", r"bowls?"],
    "dash": [r"traits?", r"dash(?:es)?"],
    "drop": [r"gouttes?", r"drops?"],
    "tablet": [r"tablettes?"],
}
# Units that are also foods: only a unit when "de" follows, and for "filet" only before a liquid.
_GUARDED = {
    "knob": (r"noix", r"\s+(?:de|d')\s*"),
    "hazel": (r"noisettes?", r"\s+(?:de|d')\s*"),
    "drizzle": (r"filets?", r"\s+(?:de|d')\s*(?=(?:huile|vinaigre|citron|jus|creme|sirop|miel|sauce|lait|tabasco|cognac|rhum|vin)\b)"),
}

_UNIT_RE = []
for _code, _pats in _ALIASES.items():
    for _p in _pats:
        _UNIT_RE.append((_code, re.compile(rf"(?:{_p})(?=$|[\s,;:()]|d')", re.I)))

# Countable units: bought and used whole. A food without a unit is countable too (lemons, onions, eggs), and may be
# halved below 2, except the ones that never are (eggs, yoghurts…).
COUNT_UNITS = {"clove", "pinch", "can", "slice", "bunch", "sprig", "branch", "leaf", "sachet", "pack", "jar", "brick", "piece", "pc",
               "knob", "hazel", "stick", "cube", "square", "dash", "drop", "tablet"}
WHOLE_FOODS = {"oeuf", "egg", "jaune", "blanc", "yolk", "white", "yaourt", "yogourt", "yogurt", "yoghurt", "petit suisse",
               "sachet", "biscuit", "cookie", "crepe", "galette", "tortilla", "wrap", "pita", "burger", "saucisse", "sausage",
               "merguez", "cuisse", "pilon", "filet", "steak", "escalope", "cordon"}


def count_step(unit: str, key: str, qty) -> float:
    """1 (round up to a whole one), 0.5 (to a half) or 0 (a measure: leave it) for a quantity in ``unit``."""
    if qty is None:
        return 0
    if unit in COUNT_UNITS:
        return 1
    if unit:
        return 0
    first = (key or "").split(" ")[0]
    if first in WHOLE_FOODS or (key or "") in WHOLE_FOODS:
        return 1
    return 0.5 if qty < 2 else 1


def round_up(q, step):
    if q is None or not step:
        return q
    import math
    return math.ceil(q / step - 1e-6) * step


# --- Quantities ---------------------------------------------------------------------------------------------------------

VULGAR = {"½": 0.5, "⅓": 1 / 3, "⅔": 2 / 3, "¼": 0.25, "¾": 0.75, "⅕": 0.2, "⅖": 0.4, "⅗": 0.6, "⅘": 0.8, "⅙": 1 / 6,
          "⅚": 5 / 6, "⅛": 0.125, "⅜": 0.375, "⅝": 0.625, "⅞": 0.875}
WORDS = {"un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6, "sept": 7, "huit": 8, "neuf": 9,
         "dix": 10, "onze": 11, "douze": 12, "quinze": 15, "vingt": 20, "a": 1, "an": 1, "one": 1, "two": 2,
         "three": 3, "four": 4, "five": 5, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
         "twelve": 12}
_V = "".join(VULGAR)
_NUM = rf"(?:\d+\s+\d+\s*[/⁄]\s*\d+|\d+\s*[/⁄]\s*\d+|\d*\s*[{_V}]|\d+(?:[.,]\d+)?)"
_WORD = r"(?:une?|deux|trois|quatre|cinq|six|sept|huit|neuf|dix|onze|douze|quinze|vingt|an?|one|two|three|four|five|seven|eight|nine|ten|eleven|twelve)"
_QTY_RE = re.compile(
    rf"^\s*(?P<q1>{_NUM}|{_WORD}(?=\s))(?:\s*(?:-|–|—|à|a|to|ou|or)\s*(?P<q2>{_NUM}))?\s*", re.I)
_HALF_RE = re.compile(r"^\s*(?:(?:une?|a)\s+)?(?:demie?|half)(?:\s*-\s*|\s+)(?:(?:an?|of)\s+)?", re.I)
_DOZEN_RE = re.compile(r"^(?:douzaines?|dozens?)\s+(?:(?:de|d'|of)\s*)?", re.I)
_CONNECT_RE = re.compile(r"^(?:de\s+|d'\s*|des\s+|du\s+|of\s+)", re.I)
_NOTE_WORDS = re.compile(r"(?:,?\s*\b(?:à volonté|au goût|selon (?:le|votre) goût|facultatif|facultative|optionnel|"
                         r"to taste|optional|as needed|if needed|pour servir|for serving)\b\.?)\s*$", re.I)


def _num(text: str):
    t = (text or "").strip().lower().replace("⁄", "/")
    if not t:
        return None
    if t in WORDS:
        return float(WORDS[t])
    m = re.fullmatch(r"(\d*)\s*([" + _V + r"])", t)
    if m:
        return (int(m.group(1)) if m.group(1) else 0) + VULGAR[m.group(2)]
    m = re.fullmatch(r"(\d+)\s+(\d+)\s*/\s*(\d+)", t)
    if m:
        d = int(m.group(3))
        return int(m.group(1)) + (int(m.group(2)) / d if d else 0)
    m = re.fullmatch(r"(\d+)\s*/\s*(\d+)", t)
    if m:
        d = int(m.group(2))
        return int(m.group(1)) / d if d else None
    try:
        return float(t.replace(",", "."))
    except ValueError:
        return None


@dataclass
class Ingredient:
    original: str
    qty: float | None = None
    qty2: float | None = None
    unit: str = ""
    food: str = ""
    note: str = ""
    section: str = ""
    key: str = field(default="")
    lang: str = "fr"            # the language the line is written in (its unit is written back in it)

    def scaled(self, factor: float) -> "Ingredient":
        """The ingredient for ``factor`` times the servings; a quantity that grows past 1 kg or 1 l is written in kg or l."""
        out = Ingredient(self.original, None if self.qty is None else self.qty * factor,
                         None if self.qty2 is None else self.qty2 * factor, self.unit, self.food, self.note, self.section,
                         self.key, self.lang)
        if abs(factor - 1) > 1e-9:
            out.tidy()
            out.round_count()
        return out

    def round_count(self):
        """A countable quantity (cloves, eggs, slices, tins… or a food without a unit) is rounded up: to a whole one, or
        to a half for a food that can be cut below 2 (½ lemon, 1 ½ onion). "1 ⅓ gousse" becomes "2 gousses"."""
        step = count_step(self.unit, self.key or food_key(self.food), self.qty2 if self.qty2 is not None else self.qty)
        if step:
            self.qty = round_up(self.qty, step)
            self.qty2 = round_up(self.qty2, step)
        return self

    def tidy(self):
        u = UNITS.get(self.unit)
        if not u or u.dim not in ("mass", "volume") or self.qty is None:
            return self
        top = self.qty2 if self.qty2 is not None else self.qty
        big = "kg" if u.dim == "mass" else "l"
        if self.unit != big and top * u.factor >= 1000:
            f = u.factor / UNITS[big].factor
            self.qty, self.unit = self.qty * f, big
            if self.qty2 is not None:
                self.qty2 *= f
        return self

    def as_dict(self):
        return {"original": self.original, "qty": self.qty, "qty2": self.qty2, "unit": self.unit, "food": self.food,
                "note": self.note, "section": self.section, "key": self.key, "lang": self.lang}


_EN = re.compile(r"\b(?:cups?|tbsps?|tsps?|tablespoons?|teaspoons?|ounces?|oz|lbs?|pounds?|cloves?|cans?|tins?|slices?|pinch|"
                 r"pinches|sprigs?|stalks?|bunch|bunches|handfuls?|packets?|of|and|to taste|large|small|medium|chopped|minced|"
                 r"diced|sliced|fresh|ground|whole|half|grams?|liters?|milliliters?)\b")
_FR = re.compile(r"\b(?:de|d'|des|du|et|c\. ?a|cuill\w*|pincees?|gousses?|grammes?|litres?|boites?|tranches?|bottes?|"
                 r"hache|haches|emince\w*|frais|fraiche|moulu|entier|demie?|une?|au|aux|ou)\b")


def detect_lang(line: str) -> str:
    """The language a line is clearly written in: "en" ("2 cloves garlic, minced"), "fr" ("200 g de farine"), or ""
    when it says nothing either way ("300 g arborio rice", "3 eggs": no English or French marker)."""
    text = fold(line)
    en, fr = len(_EN.findall(text)), len(_FR.findall(text))
    return "en" if en > fr else "fr" if fr > en else ""


def guess_lang(line: str, default: str = "fr") -> str:
    """"en" or "fr" when the line says so (:func:`detect_lang`), else ``default``."""
    return detect_lang(line) or default


def render_lang(ing: "Ingredient", ui: str = "") -> str:
    """The language a line is written back in: the one it is clearly written in, else the interface's (``ui``), else
    the one stored with it. A short line with no marker ("300 g arborio rice") follows the interface, so an English
    page never gets a French "de" / "d'" it did not have."""
    return detect_lang(ing.original) or (ui if ui in ("fr", "en") else "") or ing.lang or "fr"


def is_section(line: str) -> str:
    """The name of a group header ("Pour la sauce :", "For the dough:"), else ""."""
    line = squash(line)
    if line.endswith(":") and 1 < len(line) <= 60 and not re.match(rf"^\s*{_NUM}", line):
        return line[:-1].strip()
    return ""


# "endive(s)", "noix(x)", "tomate(es)", "râpé(e)": the plural (or feminine) marks of recipe sites, glued to the word.
_PLURAL_MARK = re.compile(r"(?<=[^\W\d_])\((?:s|x|es|e)\)", re.I)


def strip_plural_marks(text: str) -> str:
    """The text without "(s)" / "(x)" / "(es)" / "(e)" marks glued to a word: agreement does that job."""
    return squash(_PLURAL_MARK.sub("", text or ""))


# Proper nouns and brands kept with their capital when a site's line is put in lower case (folded, as words or phrases).
PROPER = {
    # places in names of foods ("moutarde de Dijon", "piment d'Espelette", "herbes de Provence")
    "dijon", "bayonne", "espelette", "provence", "parme", "guerande", "savoie", "bresse", "normandie", "bretagne",
    "alsace", "grenoble", "paris", "chine", "cayenne", "bruxelles", "bourgogne", "toulouse", "strasbourg", "montelimar", "worcestershire", "madagascar", "sichuan", "chantilly",
    # brands
    "maizena", "nutella", "tabasco", "philadelphia", "kiri", "boursin", "savora", "cointreau", "ricard", "maggi",
    "knorr", "vahine", "alsa", "oreo", "carambar", "schweppes", "coca", "nesquik", "ricore", "banania", "viandox",
    "grand marnier", "bonne maman", "saint moret", "st moret", "petit beurre", "kinder", "lu", "vache qui rit",
}


def _title(word: str) -> bool:
    letters = [c for c in word if c.isalpha()]
    return len(letters) >= 2 and letters[0].isupper() and all(c.islower() for c in letters[1:])


def lower_food(food: str) -> str:
    """A food written by a site in lower case, as a cook writes it: "Roquefort" → "roquefort", "Huile de noix" →
    "huile de noix", "Pommes De Terre" → "pommes de terre". Kept: a capital later in the name when the first word has
    one ("moutarde de Dijon": a place), words in capitals or with a capital inside (brands: "LU", "McCain"), a word with ®
    or ™, and the names of :data:`PROPER`."""
    if not food or "®" in food or "™" in food:
        return food
    tokens = re.split(r"([\s'’\-]+)", food)
    idx = [i for i, tk in enumerate(tokens) if tk and not re.fullmatch(r"[\s'’\-]+", tk)]
    folded = [fold(tokens[i]) for i in idx]
    keep = set()
    for n in range(len(idx)):                                    # names of PROPER, one to three words long
        for size in (3, 2, 1):
            if " ".join(folded[n:n + size]) in PROPER:
                keep.update(idx[n:n + size])
    caps = [i for i in idx if any(c.isalpha() for c in tokens[i]) and fold(tokens[i]) not in _STOP]
    every = len(caps) >= 2 and all(_title(tokens[i]) for i in caps)
    for n, i in enumerate(idx):
        if i in keep or not _title(tokens[i]):
            continue
        if n == 0 or every or (fold(tokens[i]) in _STOP and every):
            tokens[i] = tokens[i][0].lower() + tokens[i][1:]
    return "".join(tokens)


def site_line(line: str) -> str:
    """An ingredient line as a recipe site writes it, made ready to keep: plural marks taken out ("4 Endive(s)" → "4
    endive", shown "4 endives"), the food in lower case ("100 g de Roquefort" → "100 g de roquefort"), proper nouns and
    brands kept. The rest of the line is untouched."""
    text = strip_plural_marks(line)
    if is_section(text):                                         # "Pour la pâte :" keeps its capital
        return text
    ing = parse(text)
    food = ing.food
    if not food:
        return text
    at = text.rfind(food)
    if at < 0:
        return text
    head = re.sub(r"[^\W\d_]+", lambda m: m.group(0).lower() if _title(m.group(0)) and fold(m.group(0)) not in PROPER else m.group(0),
                  text[:at])                                     # "1 Gousse d'ail": the unit too
    return head + lower_food(food) + text[at + len(food):]


def parse(line: str, section: str = "", lang: str = "") -> Ingredient:
    """One ingredient line. Never fails: what is not understood stays in ``food`` (and the original is kept). ``lang``
    (the interface's) is the line's language when the line itself says nothing either way."""
    original = squash(line).lstrip("-•*·– ").strip()
    ing = Ingredient(original=original, section=section, lang=guess_lang(original, lang if lang in ("fr", "en") else "fr"))
    rest = strip_plural_marks(original)
    notes = []
    # A trailing "to taste" / "facultatif" is a note.
    m = _NOTE_WORDS.search(rest)
    if m and m.start() > 0:
        notes.append(m.group(0).strip(" ,."))
        rest = rest[:m.start()].rstrip(" ,")
    # Quantity: "½", "1 1/2", "2,5", "2-3", "2 à 3", "deux", "a", "un demi", "half a".
    m = _HALF_RE.match(rest)
    if m:
        ing.qty = 0.5
        rest = rest[m.end():]
    else:
        m = _QTY_RE.match(rest)
        if m and fold(m.group("q1")) in ("a", "an") and re.match(r"^(?:few|couple|little|bit)\b", rest[m.end():], re.I):
            m = None                                   # "a few sprigs": no quantity
        if m:
            q1 = _num(m.group("q1"))
            if q1 is not None:
                ing.qty = q1
                if m.group("q2"):
                    ing.qty2 = _num(m.group("q2"))
                rest = rest[m.end():]
                h = re.match(r"^(?:et\s+)?demie?\b\s*|^and\s+a\s+half\b\s*", rest, re.I)
                if h:
                    ing.qty += 0.5
                    rest = rest[h.end():]
    if ing.qty is not None:
        d = _DOZEN_RE.match(rest)
        if d:
            ing.qty *= 12
            if ing.qty2 is not None:
                ing.qty2 *= 12
            rest = rest[d.end():]
    # "1 (14 oz) can" / "1 boîte (400 g) de": a parenthesis next to the quantity or the unit is a note.
    def paren():
        nonlocal rest
        p = re.match(r"^\(([^)]{1,40})\)\s*", rest)
        if p:
            notes.insert(0, p.group(1).strip())
            rest = rest[p.end():]
    if ing.qty is not None:
        paren()
    # Unit.
    folded = fold1(rest)
    best = None
    for code, rx in _UNIT_RE:
        u = rx.match(folded)
        if u and (best is None or u.end() > best[1]):
            best = (code, u.end())
    for code, (word, after) in _GUARDED.items():
        u = re.match(rf"{word}(?={after})", folded, re.I)
        if u and (best is None or u.end() > best[1]):
            best = (code, u.end())
    if best:
        # A one-letter unit needs a quantity right before it ("2 l de lait", never "l'huile").
        code, end = best
        if not (len(folded[:end].strip()) == 1 and (ing.qty is None or folded[end:end + 1] == "'")):
            if ing.qty is not None or code not in ("g", "l", "can", "jar", "cup", "glass", "piece", "pc", "leaf", "slice", "cube", "square",
                                                   "bowl", "stick", "branch", "pack", "sachet", "brick", "tablet", "bunch", "sprig"):
                ing.unit = code
                rest = rest[end:].lstrip(" .")
                paren()
    # "de" / "d'" / "of" after a quantity or a unit.
    if ing.unit or ing.qty is not None:
        c = _CONNECT_RE.match(rest)
        if c and len(rest) > c.end():
            rest = rest[c.end():]
    # Notes: parentheses, then what follows the first comma (when something was measured).
    for p in re.findall(r"\(([^)]*)\)", rest):
        if p.strip():
            notes.append(p.strip())
    rest = squash(re.sub(r"\([^)]*\)", " ", rest))
    if "," in rest and (ing.qty is not None or ing.unit):
        rest, after = rest.split(",", 1)
        if after.strip():
            notes.append(after.strip())
    rest = rest.strip(" ,;.-")
    ing.food = rest or original
    ing.note = ", ".join(n for n in notes if n)
    ing.key = food_key(ing.food)
    return ing


def parse_lines(text: str, lang: str = "") -> list[Ingredient]:
    """Lines of a text area (or a list): headers ending with ":" become sections of the lines after them."""
    lines = text.splitlines() if isinstance(text, str) else list(text or [])
    out, section = [], ""
    for line in lines:
        line = squash(str(line))
        if not line:
            continue
        head = is_section(line)
        if head:
            section = head
            continue
        out.append(parse(line, section, lang))
    return out


# --- Writing quantities -----------------------------------------------------------------------------------------------

_FRACTIONS = [(0, ""), (1 / 8, "⅛"), (1 / 4, "¼"), (1 / 3, "⅓"), (1 / 2, "½"), (2 / 3, "⅔"), (3 / 4, "¾"), (1, "")]


def _decimal(q: float, lang: str, places=2) -> str:
    text = f"{round(q, places):.{places}f}".rstrip("0").rstrip(".")
    return text.replace(".", ",") if lang == "fr" else text


def nice_number(q: float | None, unit: str = "", lang: str = "fr") -> str:
    """A quantity as a cook writes it: grams and millilitres rounded sensibly (333.3 g → 335), other quantities in
    fractions (1.5 → "1 ½", 0.333 → "⅓"), with a decimal when no fraction is close."""
    if q is None:
        return ""
    if q <= 0:
        return "0"
    dim = UNITS[unit].dim if unit in UNITS else ""
    if dim in ("mass", "volume"):
        if q >= 100 and unit in ("g", "ml", "mg"):
            return str(int(round(q / 5) * 5))
        if q >= 10:
            return str(int(round(q)))
        if unit in ("kg", "l"):
            # 1.25 kg and 1.5 l stay as they are; anything else to one decimal (1.83 l → 1,8 l).
            if q >= 1 and abs(q * 4 - round(q * 4)) > 0.01:
                return _decimal(q, lang, 1)
            return _decimal(q, lang, 2)
        return _decimal(q, lang, 1)
    if q >= 20:
        return str(int(round(q)))
    whole = int(q)
    frac = q - whole
    value, sym = min(_FRACTIONS, key=lambda f: abs(frac - f[0]))
    if abs(frac - value) > 0.06:
        return _decimal(q, lang, 1)
    if value == 1:
        whole, sym = whole + 1, ""
    if whole == 0:
        return sym or "0"
    return f"{whole} {sym}".strip() if sym else str(whole)


def unit_label(unit: str, qty: float | None, lang: str = "fr") -> str:
    u = UNITS.get(unit)
    if not u:
        return unit
    sing, plur = u.fr if lang == "fr" else u.en
    plural = qty is not None and (qty >= 2 if lang == "fr" else qty > 1)
    return plur if plural else sing


def display_unit(qty, qty2, unit):
    """(qty, qty2, unit) in the unit a cook reads best: 1 830 ml → 1.83 l, 2 400 g → 2.4 kg, 150 cl → 1.5 l, and below
    1 kg / 1 l an odd amount in g / ml (0.33 l → 330 ml; 0.5 l stays)."""
    u = UNITS.get(unit)
    if qty is None or not u or u.dim not in ("mass", "volume"):
        return qty, qty2, unit
    top = qty2 if qty2 is not None else qty
    base = top * u.factor
    big, small = ("kg", "g") if u.dim == "mass" else ("l", "ml")
    target = unit
    if base >= 1000 and unit != big:
        target = big
    elif unit == big and top < 1 and abs(top * 4 - round(top * 4)) > 0.01:
        target = small
    if target == unit:
        return qty, qty2, unit
    f = u.factor / UNITS[target].factor
    return qty * f, None if qty2 is None else qty2 * f, target


def qty_text(ing: Ingredient, lang: str = "", ui: str = "") -> str:
    """"200 g", "2 à 3", "1 ½ c. à soupe", "" (no quantity). ``lang`` forces the language, else :func:`render_lang`."""
    lang = lang or render_lang(ing, ui)
    if ing.qty is None:
        return unit_label(ing.unit, None, lang) if ing.unit else ""
    qty, qty2, unit = display_unit(ing.qty, ing.qty2, ing.unit)
    q = nice_number(qty, unit, lang)
    if qty2 is not None and qty2 != qty:
        q += (" à " if lang == "fr" else "–") + nice_number(qty2, unit, lang)
    top = qty2 if qty2 is not None else qty
    label = unit_label(unit, top, lang) if unit else ""
    return f"{q} {label}".strip()


# --- Agreement: "1 œuf" / "3 œufs", "1 egg" / "3 eggs" ------------------------------------------------------------------

def is_plural(qty, lang: str) -> bool:
    """French puts the plural from 2 on (1 ½ gousse), English above 1 (1.5 cups)."""
    return qty is not None and (qty >= 2 - 1e-9 if lang == "fr" else qty > 1 + 1e-9)


_FR_PLURAL = {"œil": "yeux", "oeil": "yeux", "chou": "choux", "genou": "genoux", "caillou": "cailloux", "bijou": "bijoux",
              "chou-fleur": "choux-fleurs", "chou-rave": "choux-raves", "pneu": "pneus", "bleu": "bleus", "landau": "landaus",
              "bal": "bals", "festival": "festivals", "régal": "régals", "chacal": "chacals"}
_FR_SINGULAR = {v: k for k, v in _FR_PLURAL.items() if k != "oeil"}
_FR_SINGULAR.update({"noyaux": "noyau", "tuyaux": "tuyau", "boyaux": "boyau", "joyaux": "joyau", "feux": "feu",
                     "cheveux": "cheveu", "neveux": "neveu"})
# Words that end in s, x or z in the singular: they never change.
_FR_SAME = {"ananas", "radis", "pois", "noix", "riz", "maïs", "mais", "jus", "cassis", "anis", "gros", "frais", "épais",
            "gris", "bas", "mauvais", "français", "anglais", "chinois", "japonais", "niçois", "basquais", "lyonnais",
            "panais", "brebis", "souris", "os", "bras", "dos", "corps", "mœlleux", "moelleux", "creux", "doux", "roux",
            "faux", "vieux", "heureux", "nerveux", "onctueux", "crémeux", "savoureux", "prix", "choix", "croix",
            "perdrix", "nez", "couscous", "pastis", "fils", "lis", "vernis", "tamis", "cervelas"}
_FR_BREAK = {"de", "d", "du", "des", "à", "a", "au", "aux", "en", "pour", "sans", "avec", "sur", "ou", "et"}
_FR_INVARIABLE = {"bien", "tres", "trop", "assez", "peu", "plus", "moins", "tout", "pas"}


def _fr_plural(word: str) -> str:
    low = word.lower()
    if low in _FR_PLURAL:
        return _keep_case(word, _FR_PLURAL[low])
    if "-" in low or low in _FR_SAME or low.endswith(("s", "x", "z")):
        return word
    if low.endswith(("eau", "au", "eu")):
        return word + "x"
    if low.endswith("al") and len(low) > 3:
        return word[:-2] + "aux"
    return word + "s"


def _fr_singular(word: str) -> str:
    low = word.lower()
    if low in _FR_SINGULAR:
        return _keep_case(word, _FR_SINGULAR[low])
    if low in _FR_SAME or "-" in low or len(low) <= 2:
        return word
    if low.endswith("eaux"):
        return word[:-1]
    if low.endswith("aux") and len(low) > 4:
        return word[:-3] + "al"
    if low.endswith(("eux", "oux")):
        return word
    if low.endswith("s") and not low.endswith("ss"):
        return word[:-1]
    return word


_EN_PLURAL = {"leaf": "leaves", "loaf": "loaves", "half": "halves", "knife": "knives", "potato": "potatoes",
              "tomato": "tomatoes", "mango": "mangoes", "avocado": "avocados", "mouse": "mice", "goose": "geese",
              "tooth": "teeth", "foot": "feet", "child": "children", "chili": "chilies", "shelf": "shelves"}
_EN_SINGULAR = {v: k for k, v in _EN_PLURAL.items()}
_EN_SAME = {"fish", "salmon", "trout", "cod", "tuna", "shrimp", "sheep", "deer", "rice", "asparagus", "hummus", "couscous",
            "molasses", "swiss", "grits", "series", "species", "bass", "squash", "watercress", "cress", "lettuce", "bread"}
_EN_BREAK = {"of", "with", "for", "in", "and", "or", "to"}


def _en_plural(word: str) -> str:
    low = word.lower()
    if low in _EN_PLURAL:
        return _keep_case(word, _EN_PLURAL[low])
    if low in _EN_SAME or low.endswith("s"):
        return word
    if low.endswith(("x", "z", "ch", "sh")):
        return word + "es"
    if low.endswith("y") and len(low) > 1 and low[-2] not in "aeiou":
        return word[:-1] + "ies"
    return word + "s"


def _en_singular(word: str) -> str:
    low = word.lower()
    if low in _EN_SINGULAR:
        return _keep_case(word, _EN_SINGULAR[low])
    if low in _EN_SAME or len(low) <= 2 or low.endswith(("ss", "us", "is")):
        return word
    if low.endswith("ies") and len(low) > 4:
        return word[:-3] + "y"
    if low.endswith("oes"):
        return word[:-2]
    if low.endswith(("ches", "shes", "xes", "zes")):
        return word[:-2]
    if low.endswith("s"):
        return word[:-1]
    return word


def _keep_case(original: str, new: str) -> str:
    return new[:1].upper() + new[1:] if original[:1].isupper() else new


def agree(food: str, plural: bool, lang: str = "fr") -> str:
    """The food in the singular or the plural. French: every word before the first preposition agrees ("pommes de
    terre", "oignons rouges", "jaunes d'œuf"); English: the last word before "of", "with"… ("red onions")."""
    if not food:
        return food
    tokens = re.split(r"(\s+|['’])", food)
    words = [i for i, t in enumerate(tokens) if t and not t.isspace() and t not in ("'", "’")]
    head = []
    for i in words:
        low = fold(tokens[i])
        if (lang == "fr" and low in _FR_BREAK) or (lang != "fr" and low in _EN_BREAK) or tokens[i].startswith(("(", ",")):
            break
        if i + 1 < len(tokens) and tokens[i + 1] in ("'", "’"):        # "d'", "l'": a preposition or an article
            break
        if re.search(r"[0-9,;()]", tokens[i]):
            break
        if lang == "fr" and low in _FR_INVARIABLE:                    # "tomates bien mûres": the adverb stays as it is
            continue
        head.append(i)
    if not head:
        return food
    if lang == "fr":
        change = _fr_plural if plural else _fr_singular
        targets = head
    else:
        change = _en_plural if plural else _en_singular
        targets = head[-1:]
    for i in targets:
        low = tokens[i].lower()
        if lang == "fr" and (low in _EN_PLURAL or low in _EN_SINGULAR):     # "tomatoes" in a line read as French
            tokens[i] = (_en_plural if plural else _en_singular)(tokens[i])
        else:
            tokens[i] = change(tokens[i])
    return "".join(tokens)


def _elide(food: str) -> str:
    return "d'" if re.match(r"^[aeiouyhâàéèêëîïôöûüœæ]", fold(food[:1]) or "x", re.I) and not re.match(r"^h[aeiou]r", food, re.I) else "de "


def food_text(ing: Ingredient, lang: str = "", ui: str = "") -> str:
    """The food with its connector: "de farine", "d'huile d'olive" (after a unit, in French), "flour". ``lang`` forces
    the language, else :func:`render_lang`: no French connector on a line not written in French on an English page."""
    lang = lang or render_lang(ing, ui)
    if ing.unit and lang == "fr" and ing.unit not in ("",):
        return _elide(ing.food) + ing.food
    if not ing.unit and ing.qty is not None:
        qty, qty2, _ = display_unit(ing.qty, ing.qty2, ing.unit)
        return agree(ing.food, is_plural(qty2 if qty2 is not None else qty, lang), lang)
    return ing.food


def line_text(ing: Ingredient, lang: str = "", ui: str = "") -> str:
    """The whole line, written again from its parts (Markdown export, shopping list, share text)."""
    lang = lang or render_lang(ing, ui)
    q = qty_text(ing, lang)
    text = f"{q} {food_text(ing, lang)}".strip() if q else ing.food
    if ing.note:
        text += f" ({ing.note})"
    return text


# --- Merging (shopping list) --------------------------------------------------------------------------------------------

def compatible(unit_a: str, unit_b: str) -> bool:
    """Two quantities can be added: same unit, or the same safe dimension (mass, volume, spoons)."""
    if unit_a == unit_b:
        return True
    a, b = UNITS.get(unit_a), UNITS.get(unit_b)
    return bool(a and b and a.dim and a.dim == b.dim)


def add_quantities(qa: float | None, ua: str, qb: float | None, ub: str):
    """(quantity, unit) of a + b, or None when they cannot be added. The result keeps the unit when both have it,
    else goes to the dimension's base and back up to a readable unit (1250 g → 1.25 kg)."""
    if qa is None and qb is None:
        return (None, ua) if ua == ub else None
    if qa is None or qb is None or not compatible(ua, ub):
        return None
    if ua == ub:
        total = qa + qb
        if ua in COUNT_UNITS:
            total = round_up(total, 1)
        return total, ua
    dim = UNITS[ua].dim
    total = qa * UNITS[ua].factor + qb * UNITS[ub].factor
    return readable(total, dim)


def readable(base_total: float, dim: str):
    if dim == "mass":
        return (base_total / 1000, "kg") if base_total >= 1000 else (base_total, "g")
    if dim == "volume":
        return (base_total / 1000, "l") if base_total >= 1000 else (base_total, "ml")
    if dim == "spoon":
        return (base_total / 3, "tbsp") if abs(base_total / 3 - round(base_total / 3)) < 1e-9 else (base_total, "tsp")
    return base_total, ""
