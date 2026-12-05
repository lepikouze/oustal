"""Names of levels and rooms as people and plans write them.

* ``level_key``: one key for the names of the same floor, so that a plan that says "RDC" lands on "Rez-de-chaussée"
  (ground floor = 0, first floor = 1, basement = -1, attic). Domus never creates a level whose key is already taken.
* ``tidy_room``: a name read in capitals on a plan ("SALLE D'EAU", "DEGT", "RANGEMENT/CELLIER") written as people
  write it ("Salle d'eau", "Dégagement", "Rangement / cellier"); a name already in mixed case is kept.
* ``room_key``: one key for the names of the same room ("Bains" and "Salle de bains", "PL" and "Placards"), to spot
  the probable duplicates when a plan has both a table of areas and labels in the drawing.
"""
from __future__ import annotations

import re

from .text import fold

# --- Levels --------------------------------------------------------------------------------------------------------------------

_ORDINALS = {"premier": 1, "premiere": 1, "first": 1, "deuxieme": 2, "second": 2, "seconde": 2, "troisieme": 3, "third": 3,
             "quatrieme": 4, "fourth": 4}
_LEVEL_WORDS = {
    "0": ("rdc", "rez de chaussee", "rez chaussee", "ground floor", "ground", "gf", "rez", "plain pied", "plainpied"),
    "-1": ("sous sol", "soussol", "ss", "cave", "caves", "basement", "cellar"),
    "attic": ("combles", "comble", "grenier", "attic", "attics", "combles amenages", "combles amenageables"),
    "1": ("etage", "l etage", "upstairs", "first floor"),
}
_LEVEL_INDEX = {w: k for k, words in _LEVEL_WORDS.items() for w in words}


def _plain(name) -> str:
    s = fold(name).replace("’", "'")
    s = re.sub(r"[^a-z0-9+\-]+", " ", s)
    s = re.sub(r"(?<![a-z0-9])-(?!\d)|(?<=[a-z])-(?=[a-z])", " ", s)   # "sous-sol" → "sous sol"; "-1" stays
    return " ".join(s.split())


def level_key(name) -> str:
    """"0", "1", "2", "-1", "attic"… for the names of a known floor, else the name folded ("name:mezzanine")."""
    s = _plain(name)
    s = re.sub(r"^(?:niveau|level|floor|etage)\s+(?=[-+r0-9])", "", s)          # "Niveau 0", "Level -1", "Étage 1"
    s = re.sub(r"^(?:niveau|level)\s+(?=[a-z])", "", s)                       # "Niveau : RDC" → "rdc"
    if s in _LEVEL_INDEX:
        return _LEVEL_INDEX[s]
    m = re.fullmatch(r"r?\s*([+-]?)\s*(\d{1,2})", s)                          # "R+1", "R-1", "1", "-1", "R0"
    if m:
        n = int(m.group(2))
        return str(-n if m.group(1) == "-" else n)
    m = re.fullmatch(r"(\d{1,2})\s*(?:er|ere|e|eme|em|nd|st|rd|th)?\s+(?:etage|floor)", s)   # "1er étage", "2e étage", "2nd floor"
    if m:
        return m.group(1)
    m = re.fullmatch(r"([a-z]+)\s+(?:etage|floor)", s)                       # "premier étage", "second floor"
    if m and m.group(1) in _ORDINALS:
        return str(_ORDINALS[m.group(1)])
    return "name:" + s


def same_level(a, b) -> bool:
    return level_key(a) == level_key(b)


def find_level(levels, name):
    """The level of ``levels`` (dicts with "name") that ``name`` stands for, else None."""
    key = level_key(name)
    for lv in levels:
        if level_key(lv["name"]) == key:
            return lv
    return None


# --- Room names ------------------------------------------------------------------------------------------------------------------

# Words of French room names whose accents capitals drop, and abbreviations of plans. Keys are folded.
_WORDS = {
    "entree": "entrée", "sejour": "séjour", "degagement": "dégagement", "degagements": "dégagements", "debarras": "débarras",
    "etage": "étage", "veranda": "véranda", "reserve": "réserve", "sechoir": "séchoir", "sechage": "séchage", "piece": "pièce",
    "pieces": "pièces", "velo": "vélo", "velos": "vélos", "bibliotheque": "bibliothèque", "reception": "réception",
    "dependance": "dépendance", "depot": "dépôt", "exterieur": "extérieur", "exterieure": "extérieure", "interieur": "intérieur",
    "a": "à", "prive": "privé", "privee": "privée", "theatre": "théâtre", "cafe": "café", "cles": "clés", "cave": "cave",
    "ecurie": "écurie", "etable": "étable", "chaufferie": "chaufferie", "lingerie": "lingerie", "ete": "été", "verriere": "verrière",
    "privatif": "privatif", "detente": "détente", "matieres": "matières", "electrique": "électrique", "electricite": "électricité",
    "etude": "étude", "salle": "salle", "eau": "eau", "chambre": "chambre",
}
_ABBREV = {"pl": "placards", "plac": "placard", "degt": "dégagement", "dgt": "dégagement", "dgmt": "dégagement",
           "sdb": "salle de bains", "sde": "salle d'eau", "cuis": "cuisine", "sam": "salle à manger"}
_KEEP_UPPER = {"wc", "rdc", "tv", "vmc"}


def _tidy_word(w: str) -> str:
    parts = w.split("'")
    out = []
    for p in parts:
        core = re.match(r"^([^0-9A-Za-zÀ-ÿ]*)(.*?)([^0-9A-Za-zÀ-ÿ]*)$", p)
        lead, body, tail = core.group(1), core.group(2), core.group(3)
        key = fold(body).replace(".", "")
        if key in _KEEP_UPPER:
            body = body.upper()
        elif len(parts) == 1 and key in _ABBREV:
            body = _ABBREV[key]
        elif key in _WORDS:
            body = _WORDS[key]
        else:
            body = body.lower()
        out.append(lead + body + tail)
    return "'".join(out)


def tidy_room(name) -> str:
    """A room name read in capitals, written as people do: "SALLE D'EAU" → "Salle d'eau", "PL" → "Placards",
    "RANGEMENT/CELLIER" → "Rangement / cellier", "WC" stays. A name with small letters is kept as it is."""
    s = " ".join(str(name or "").split())
    if not s or not re.search(r"[A-Za-zÀ-ÿ]", s) or re.search(r"[a-zß-ÿ]", s):
        return s
    s = s.replace("’", "'")
    s = re.sub(r"\s*/\s*", " / ", s)
    words = [_tidy_word(w) for w in s.split(" ")]
    out = " ".join(words)
    i = next((k for k, c in enumerate(out) if c.isalpha()), None)
    if i is not None and not out[i:].startswith("WC"):
        out = out[:i] + out[i].upper() + out[i + 1:]
    return out


# Groups of names for the same room (folded, without numbers). The first is the key.
_ROOM_GROUPS = (
    ("salle de bains", "salle de bain", "bains", "bain", "sdb", "bathroom", "bath"),
    ("salle d'eau", "salle d eau", "douche", "douches", "sde", "shower", "shower room"),
    ("sejour", "salon", "living", "living room", "salle de sejour", "lounge", "piece de vie", "piece a vivre", "sitting room", "sejour salon",
     "salon sejour", "salon salle a manger", "sejour salle a manger", "sejour cuisine"),
    ("degagement", "degagements", "degt", "dgt", "dgmt", "couloir", "corridor", "hallway", "circulation", "circulations"),
    ("placard", "placards", "pl", "plac", "cupboard", "cupboards", "closet", "closets", "penderie"),
    ("cuisine", "kitchen", "coin cuisine", "cuis", "kitchenette"),
    ("wc", "w c", "toilettes", "toilette", "toilet", "toilets"),
    ("entree", "entrance", "hall d'entree", "hall d entree", "entry"),
    ("chambre", "ch", "bedroom", "bed room"),
    ("salle a manger", "sam", "dining room", "dining"),
    ("bureau", "office", "study"),
    ("buanderie", "laundry", "laundry room", "utility room"),
    ("balcon", "balcony"),
    ("terrasse", "terrace"),
    ("rangement", "rangements", "storage", "debarras", "storeroom", "store room"),
    ("dressing", "walk in closet", "walk-in closet"),
    ("garage",),
    ("cellier",),
    ("loggia",),
)
_ROOM_INDEX = {w: g[0] for g in _ROOM_GROUPS for w in g}


def room_key(name) -> str:
    """The same key for names of the same room: "Bains" and "SALLE DE BAINS", "Douche" and "Salle d'eau", "Chambre 1"
    and "Bedroom 1" (the number is kept: "Chambre 1" and "Chambre 2" are two rooms)."""
    s = fold(name).replace("’", "'")
    s = re.sub(r"[^a-z0-9']+", " ", s).strip()
    m = re.fullmatch(r"(.*?)\s*(?:n\s*)?(\d{1,3})", s)
    word, num = (m.group(1).strip(), m.group(2)) if m and m.group(1).strip() else (s, "")
    word = _ROOM_INDEX.get(word, _ROOM_INDEX.get(word.replace("'", " "), word))
    return f"{word} {num}".strip()
