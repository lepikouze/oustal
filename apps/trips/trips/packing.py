"""Ready-made packing lists, written for people leaving from France (identity card or passport, European health
insurance card, plug adapter outside the EU's plugs…). Each entry: (French name, English name, category, one per
traveller?, quantity, essential). Items "per traveller" get one line per traveller; the others are common.
Quantities are for about a week; the assistant adapts them to the length, the season and the activities."""
from __future__ import annotations

CATEGORIES = ["documents", "money", "tech", "health", "toiletries", "clothes", "gear", "kids", "work", "food", "other"]

TEMPLATES: dict[str, tuple[str, str, list[tuple]]] = {
    "essentials": ("Essentiels", "Essentials", [
        ("Carte d'identité ou passeport", "ID card or passport", "documents", True, 1, True),
        ("Carte européenne d'assurance maladie", "European health insurance card", "documents", True, 1, True),
        ("Attestation d'assurance voyage", "Travel insurance certificate", "documents", False, 1, False),
        ("Réservations (copie hors ligne)", "Bookings (offline copy)", "documents", False, 1, False),
        ("Permis de conduire", "Driving licence", "documents", False, 1, False),
        ("Carte bancaire + un peu de liquide", "Bank card + some cash", "money", True, 1, True),
        ("Téléphone + chargeur", "Phone + charger", "tech", True, 1, True),
        ("Adaptateur de prise (selon le pays)", "Plug adapter (depending on the country)", "tech", False, 1, False),
        ("Batterie externe", "Power bank", "tech", False, 1, False),
        ("Écouteurs", "Earphones", "tech", True, 1, False),
        ("Médicaments (en cabine) + ordonnance", "Medicines (in the cabin) + prescription", "health", True, 1, True),
        ("Petite trousse de secours", "Small first-aid kit", "health", False, 1, False),
        ("Brosse à dents + dentifrice", "Toothbrush + toothpaste", "toiletries", True, 1, False),
        ("Déodorant", "Deodorant", "toiletries", True, 1, False),
        ("Sous-vêtements", "Underwear", "clothes", True, 7, False),
        ("Chaussettes", "Socks", "clothes", True, 7, False),
        ("T-shirts / hauts", "T-shirts / tops", "clothes", True, 5, False),
        ("Pantalons / shorts", "Trousers / shorts", "clothes", True, 3, False),
        ("Pyjama", "Pyjamas", "clothes", True, 1, False),
        ("Chaussures de marche confortables", "Comfortable walking shoes", "clothes", True, 1, False),
        ("Veste légère", "Light jacket", "clothes", True, 1, False),
        ("Gourde", "Water bottle", "gear", True, 1, False),
        ("Petit sac à dos", "Day bag", "gear", True, 1, False),
    ]),
    "city": ("Ville", "City break", [
        ("Chaussures de marche confortables", "Comfortable walking shoes", "clothes", True, 1, True),
        ("Une tenue pour un dîner", "An outfit for a dinner out", "clothes", True, 1, False),
        ("Parapluie pliant", "Compact umbrella", "gear", False, 1, False),
        ("Appli ou carte de transports en commun", "Public transport app or card", "documents", True, 1, False),
        ("Cartes hors ligne téléchargées", "Offline maps downloaded", "tech", True, 1, False),
        ("Sac bandoulière (contre les pickpockets)", "Cross-body bag (against pickpockets)", "gear", True, 1, False),
    ]),
    "beach": ("Plage", "Beach", [
        ("Maillot de bain", "Swimsuit", "clothes", True, 2, True),
        ("Crème solaire indice 50", "Sunscreen SPF 50", "toiletries", False, 1, True),
        ("Lunettes de soleil", "Sunglasses", "clothes", True, 1, True),
        ("Chapeau ou casquette", "Sun hat or cap", "clothes", True, 1, False),
        ("Sandales / tongs", "Sandals / flip-flops", "clothes", True, 1, False),
        ("Serviette de plage", "Beach towel", "gear", True, 1, False),
        ("Après-soleil", "After-sun", "toiletries", False, 1, False),
        ("Anti-moustiques", "Insect repellent", "health", False, 1, False),
        ("T-shirt anti-UV", "UV rash vest", "clothes", True, 1, False),
        ("Pochette étanche pour le téléphone", "Waterproof pouch for the phone", "gear", False, 1, False),
        ("Masque et tuba", "Mask and snorkel", "gear", True, 1, False),
    ]),
    "ski": ("Ski", "Ski / snow", [
        ("Veste de ski", "Ski jacket", "clothes", True, 1, True),
        ("Pantalon de ski", "Ski trousers", "clothes", True, 1, True),
        ("Sous-vêtements thermiques", "Thermal base layers", "clothes", True, 2, True),
        ("Polaire", "Fleece", "clothes", True, 2, False),
        ("Chaussettes de ski", "Ski socks", "clothes", True, 3, False),
        ("Gants ou moufles", "Gloves or mittens", "clothes", True, 1, True),
        ("Tour de cou", "Neck warmer", "clothes", True, 1, False),
        ("Bonnet", "Beanie", "clothes", True, 1, False),
        ("Masque de ski", "Ski goggles", "gear", True, 1, True),
        ("Casque (ou à louer)", "Helmet (or to rent)", "gear", True, 1, False),
        ("Après-ski", "Snow boots", "clothes", True, 1, False),
        ("Stick à lèvres avec protection solaire", "Lip balm with SPF", "toiletries", True, 1, False),
        ("Crème solaire (altitude)", "Sunscreen (high altitude)", "toiletries", False, 1, False),
        ("Chauffe-mains", "Hand warmers", "gear", False, 4, False),
        ("Forfait / réservation", "Lift pass / booking", "documents", True, 1, False),
    ]),
    "business": ("Travail", "Business", [
        ("Tenues de travail", "Work outfits", "clothes", True, 2, True),
        ("Chaussures de ville", "Smart shoes", "clothes", True, 1, False),
        ("Ordinateur + chargeur", "Laptop + charger", "tech", True, 1, True),
        ("Adaptateur pour présenter (HDMI / USB-C)", "Presentation adapter (HDMI / USB-C)", "tech", True, 1, False),
        ("Cartes de visite", "Business cards", "work", True, 1, False),
        ("Carnet + stylo", "Notebook + pen", "work", True, 1, False),
        ("Défroisseur ou spray antifroissage", "Travel steamer or wrinkle spray", "gear", False, 1, False),
        ("Pochette pour les justificatifs de frais", "Folder for expense receipts", "work", True, 1, False),
    ]),
    "baby": ("Bébé", "Baby & toddler", [
        ("Couches (environ 8 par jour)", "Nappies (about 8 a day)", "kids", False, 40, True),
        ("Lingettes", "Wipes", "kids", False, 3, True),
        ("Crème pour le change", "Nappy cream", "kids", False, 1, False),
        ("Tapis à langer de voyage", "Travel change mat", "kids", False, 1, False),
        ("Lait infantile / repas", "Formula / baby food", "kids", False, 1, True),
        ("Biberons + goupillon", "Bottles + bottle brush", "kids", False, 1, False),
        ("Vêtements bébé (2 tenues par jour)", "Baby clothes (2 outfits a day)", "kids", False, 14, False),
        ("Gigoteuse", "Baby sleeping bag", "kids", False, 2, False),
        ("Doliprane pédiatrique + thermomètre", "Children's paracetamol + thermometer", "health", False, 1, True),
        ("Poussette / porte-bébé", "Stroller / carrier", "kids", False, 1, False),
        ("Siège auto (ou à réserver avec la voiture)", "Car seat (or to book with the car)", "kids", False, 1, False),
        ("Doudou + livres", "Comforter + books", "kids", False, 1, False),
        ("En-cas pour le trajet", "Snacks for the journey", "kids", False, 1, False),
        ("Carte d'identité ou passeport de l'enfant", "Child's ID card or passport", "documents", False, 1, True),
        ("Carnet de santé", "Health record book", "documents", False, 1, False),
    ]),
    "hiking": ("Randonnée", "Hiking", [
        ("Chaussures de randonnée déjà portées", "Broken-in hiking boots", "clothes", True, 1, True),
        ("Veste imperméable", "Rain jacket", "clothes", True, 1, True),
        ("Chaussettes de randonnée", "Hiking socks", "clothes", True, 4, False),
        ("Vêtements à séchage rapide", "Quick-dry layers", "clothes", True, 3, False),
        ("Sac à dos 20–30 L", "Daypack 20–30 L", "gear", True, 1, True),
        ("2 L d'eau / poche à eau", "2 L of water / bladder", "gear", True, 1, True),
        ("Lampe frontale", "Head torch", "gear", True, 1, False),
        ("Pansements ampoules", "Blister plasters", "health", False, 1, False),
        ("En-cas pour la marche", "Trail snacks", "food", False, 1, False),
        ("Cartes IGN / traces hors ligne", "Offline trail maps", "tech", True, 1, False),
        ("Crème solaire + chapeau", "Sunscreen + hat", "toiletries", True, 1, False),
    ]),
    "camping": ("Camping", "Camping", [
        ("Tente", "Tent", "gear", False, 1, True),
        ("Sac de couchage", "Sleeping bag", "gear", True, 1, True),
        ("Matelas de sol", "Sleeping mat", "gear", True, 1, True),
        ("Réchaud + cartouche de gaz", "Stove + gas", "gear", False, 1, False),
        ("Popote + couverts", "Cookware + cutlery", "gear", False, 1, False),
        ("Lampe frontale + piles", "Head torch + batteries", "gear", True, 1, False),
        ("Pastilles ou filtre à eau", "Water filter or tablets", "gear", False, 1, False),
        ("Couteau multifonction", "Multi-tool", "gear", False, 1, False),
        ("Sacs poubelle", "Rubbish bags", "gear", False, 3, False),
        ("Anti-moustiques", "Insect repellent", "health", False, 1, False),
    ]),
    "winter": ("Grand froid", "Cold weather", [
        ("Manteau chaud", "Warm coat", "clothes", True, 1, True),
        ("Sous-vêtements thermiques", "Thermal layers", "clothes", True, 2, False),
        ("Chaussettes en laine", "Wool socks", "clothes", True, 4, False),
        ("Gants", "Gloves", "clothes", True, 1, False),
        ("Écharpe + bonnet", "Scarf + beanie", "clothes", True, 1, False),
        ("Chaussures imperméables", "Waterproof boots", "clothes", True, 1, False),
        ("Crème hydratante + baume à lèvres", "Moisturiser + lip balm", "toiletries", True, 1, False),
    ]),
}

NAMES = tuple(TEMPLATES)


def label(key, lang="fr") -> str:
    t = TEMPLATES.get(key)
    return (t[0] if lang == "fr" else t[1]) if t else key


def entries(key, lang="fr"):
    """[(name, category, per_traveller, qty, essential)] of a template in the language of the person."""
    t = TEMPLATES.get(key)
    if not t:
        return []
    return [((fr if lang == "fr" else en), cat, per, qty, ess) for fr, en, cat, per, qty, ess in t[2]]
