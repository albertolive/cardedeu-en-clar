"""Declarative municipal taxonomy, topic matching, title cleanup and privacy gate."""

from __future__ import annotations

import re
import unicodedata

SECTIONS = (
    "Urbanisme",
    "Territori",
    "Educació",
    "Diners públics",
    "Ordenances",
    "Cures",
    "Participació",
    "Infància",
    "Ocupació",
    "Medi ambient",
    "Serveis",
    "Cultura",
    "Administració",
)

SOURCES = ("Ajuntament", "e-Tauler", "BOPB", "DOGC")

ACRONYMS = {
    "poum",
    "peam",
    "raee",
    "ue",
    "bopb",
    "dogc",
    "gim10",
    "c10",
    "aodl",
    "tac",
    "emb",
    "ampa",
    "afa",
    "ibi",
    "iva",
    "tic",
    "ap",
    "a1",
    "a2",
    "c1",
    "c2",
    "cpnl",
    "lgtbi",
    "ods",
    "pmus",
    "rom",
}

PRIVATE_PATTERNS = (
    re.compile(
        r"\b(?:llist(?:a|es)|relacio(?:ns)?)\s+(?:(?:provisional(?:s)?|definitiv(?:a|es))\s+)?(?:d'|de\s+)(?:(?:persones|aspirants|candidat(?:s|es))\s+)?(?:admes(?:os|es)|exclos(?:os|es))\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bresultat(?:s)?\s+(?:(?:de\s+(?:la\s+|les\s+|l'|els\s+)?|del\s+)?(?:valoracio(?:ns)?|merits|1a\s+prova|2a\s+prova|3a\s+prova|proces\s+selectiu)|(?:de\s+(?:la\s+|les\s+|l'|els\s+)?|del\s+)?(?:prov(?:a|es)|entrevista)\s+(?:del\s+)?proces\s+selectiu)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bproposta\s+(?:de\s+)?nomenament\b", re.IGNORECASE),
    re.compile(r"\bninxol\b|\bdret\s+funerari\b", re.IGNORECASE),
    re.compile(r"\batorgar\s+i\s+desestimar\b", re.IGNORECASE),
    re.compile(r"\bcomptabilitzacio\s+de\s+despeses\b", re.IGNORECASE),
    re.compile(
        r"\bconvocatoria\s+(?:(?:de\s+(?:la\s+|les\s+|l'|els\s+|una\s+|un\s+)?|d'(?:una\s+)?)?)(?:prov(?:a|es)|1a\s+prova|2a\s+prova|3a\s+prova|entrevista)\b",
        re.IGNORECASE,
    ),
)

CATEGORY_TO_SECTION = {
    "urbanisme": "Urbanisme",
    "planejament": "Urbanisme",
    "territori": "Territori",
    "medi ambient": "Medi ambient",
    "educacio": "Educació",
    "hisenda": "Diners públics",
    "pressupost": "Diners públics",
    "normativa": "Ordenances",
    "ordenances": "Ordenances",
    "serveis socials": "Cures",
    "benestar": "Cures",
    "participacio": "Participació",
    "infancia": "Infància",
    "esports": "Infància",
    "ocupacio": "Ocupació",
    "recursos humans": "Ocupació",
    "cultura": "Cultura",
    "serveis": "Serveis",
    "administracio": "Administració",
}

SECTION_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Urbanisme", ("poum", "urbanistic", "planejament", "llicencia d'obres")),
    ("Territori", ("serreta", "mobilitat", "rodalies", "carretera", "cami", "camins")),
    ("Cures", ("ajuts habitatge", "prestacions", "atencio domiciliaria", "ajuda a domicili", "casals", "gent gran", "serveis socials", "violencies masclistes")),
    ("Ordenances", ("ordenanca", "reglament", "normativa", "preus publics", "taxes")),
    ("Participació", ("pressupostos participatius", "pressupost participatiu")),
    ("Diners públics", ("pressupost", "modificacio de credit", "modificacio credit", "modificacio pressupostaria", "subvencio", "suplement de credit", "credit extraordinari")),
    ("Serveis", ("fonts publiques", "asfaltatge", "voluminosos", "cubells", "clavegueram", "enllumenat", "neteja", "recollida porta a porta")),
    ("Medi ambient", ("educacio ambiental", "peam", "residus", "reciclem", "reciclatge", "arbres", "riera", "torrent", "ambiental", "bomba de calor", "aerotermica", "energia")),
    ("Educació", ("escola", "bressol", "institut", "preinscripcio", "matricula", "beques", "educacio")),
    ("Participació", ("consulta publica", "participacio", "eleccions", "votar", "regidores i regidors de barri", "regidores i regidors de barris", "ple municipal")),
    ("Infància", ("esport", "esportiu", "infancia", "joves", "violencies en l'ambit esportiu", "gim10", "club")),
    ("Ocupació", ("curs d'atencio", "formacio", "mongia", "borsa de treball", "proces de seleccio", "proces selectiu", "plantilla de personal", "mercat", "comerc")),
    ("Cultura", ("museu", "exposicio", "teatre", "tac", "concert", "sibil", "fira", "biblioteca", "cultura", "documental", "nadal")),
    ("Administració", ("butlleti municipal", "calendari", "ajuntament")),
)

TOPIC_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("El nou POUM", ("poum", "pla d'ordenacio urbanistica")),
    ("La Serreta", ("serreta",)),
    ("Escoles bressol", ("la granada", "escola bressol", "can serra", "els daus")),
    ("Pressupost municipal", ("pressupost", "pressupostos", "modificacio credit", "modificacio de credit", "modificacio pressupostaria")),
    ("Gestió dels residus", ("residus", "porta a porta", "voluminosos", "cubells", "reciclem")),
    ("Atenció domiciliària", ("atencio domiciliaria", "ajuda a domicili")),
    ("Eleccions municipals", ("eleccions municipals", "votar")),
    ("Esport segur", ("violencies en l'ambit esportiu", "gim10")),
    ("La Mongia", ("mongia", "atencio sociosanitaria")),
    ("Arbres i rieres", ("vallforners", "torrent llibre", "plantacio", "arbres", "peam", "educacio ambiental")),
    ("Agenda cultural", ("museu", "sibil", "tac", "fira de nadal", "biblioteca")),
)


def norm(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    plain = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return " ".join(plain.replace("’", "'").replace("´", "'").split())


def _has_term(haystack: str, term: str) -> bool:
    return bool(re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", haystack))


def is_public(title: str, excerpt: str = "") -> bool:
    hay = norm(title + " " + excerpt) if excerpt else norm(title)
    return not any(pat.search(hay) for pat in PRIVATE_PATTERNS)


def clean_title(raw: str) -> str:
    text = " ".join(raw.replace("´", "’").replace("'", "’").split()).rstrip(".")
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return text
    upper_ratio = sum(1 for c in letters if c.isupper()) / len(letters)
    if upper_ratio < 0.65:
        return text

    lowered = text.lower()
    lowered = re.sub(r"^\s*anunci\s+(?:d['’]|de\s+la\s+|de\s+)?", "", lowered)
    words = lowered.split(" ")
    rebuilt = []
    for idx, word in enumerate(words):
        stripped = re.sub(r"^[^a-zà-ÿ0-9]+|[^a-zà-ÿ0-9]+$", "", word)
        if stripped in ACRONYMS:
            word = word.replace(stripped, stripped.upper())
        elif stripped == "cardedeu":
            word = word.replace(stripped, "Cardedeu")
        elif idx == 0 and word:
            word = word[0].upper() + word[1:]
        rebuilt.append(word)
    result = " ".join(rebuilt).strip()
    return result[0].upper() + result[1:] if result else text


def _match(
    rules: tuple[tuple[str, tuple[str, ...]], ...],
    haystack: str,
    allowed: set[str] | None = None,
) -> str | None:
    for name, words in rules:
        if allowed is not None and name not in allowed:
            continue
        if any(_has_term(haystack, w) for w in words):
            return name
    return None


def classify(
    title: str,
    excerpt: str = "",
    *,
    category: str | None = None,
    existing_topics: tuple[str, ...] = (),
) -> dict[str, str | bool | None]:
    title_norm = norm(title)
    hay = norm(title + " " + excerpt[:500])

    section = _match(SECTION_RULES, title_norm)
    if not section and category:
        cat_norm = norm(category)
        section = next(
            (sec for key, sec in CATEGORY_TO_SECTION.items() if _has_term(cat_norm, key)),
            None,
        )
    section = section or _match(SECTION_RULES, hay) or "Administració"

    allowed = set(existing_topics) if existing_topics else None
    topic = _match(TOPIC_RULES, title_norm, allowed) or _match(TOPIC_RULES, hay, allowed)

    return {
        "section": section,
        "topic": topic,
        "public": is_public(title, excerpt),
    }
