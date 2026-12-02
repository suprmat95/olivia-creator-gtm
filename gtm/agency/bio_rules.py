"""Regole testuali su bio ed email (spec §5, CLAUDE.md). Niente rete: solo testo e config."""

import re
from urllib.parse import urlparse

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}")
MENTION = re.compile(r"(?<![\w.@])@([A-Za-z0-9_](?:[A-Za-z0-9_.]{0,28}[A-Za-z0-9_])?)")
WINDOW = 60  # caratteri dopo la parola di management in cui cercare il contatto


def emails(text: str | None) -> list[str]:
    return sorted({e.lower() for e in EMAIL.findall(text or "")})


def mentions(text: str | None, own: str = "") -> list[str]:
    """@menzioni (senza @), escluse le email e l'handle `own`."""
    found = {m.lower() for m in MENTION.findall(EMAIL.sub(" ", text or ""))}
    return sorted(found - {own.lower()})


def domain(email: str) -> str:
    return email.rsplit("@", 1)[1].lower()


def is_personal(email: str, providers: list[str]) -> bool:
    return domain(email) in {p.lower() for p in providers}


def _norm(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def own_domain(dom: str, handle: str, full_name: str | None, external_url: str | None) -> bool:
    """Il dominio è del creator: è il suo sito (link in bio) o il nome somiglia a handle o nome."""
    dom = dom.lower().removeprefix("www.")
    if external_url and (urlparse(external_url).hostname or "").lower().removeprefix("www.") == dom:
        return True
    label = _norm(dom.split(".")[-2] if "." in dom else dom)  # studio.giuliafit.it → giuliafit
    h = _norm(handle)
    if len(label) >= 4 and len(h) >= 4 and (label in h or h in label):
        return True
    tokens = [_norm(t) for t in re.split(r"\W+", full_name or "")]
    return any(len(t) >= 5 and t in label for t in tokens)


def management_contacts(bio: str | None, handle: str, keywords: list[str]) -> list[tuple[str, str]]:
    """Coppie (parola di management, contatto): il contatto è un'email o una @menzione diversa dal
    creator, sulla stessa riga ed entro WINDOW caratteri dopo la parola."""
    kw = re.compile(r"\b(" + "|".join(re.escape(k) for k in keywords) + r")\b", re.IGNORECASE)
    found = []
    for line in (bio or "").splitlines():
        for match in kw.finditer(line):
            window = line[match.end() : match.end() + WINDOW]
            word = match.group(1).lower()
            found += [(word, e) for e in emails(window)]
            found += [(word, f"@{m}") for m in mentions(window, own=handle)]
    return found


def account_is_agency(category: str | None, bio: str | None, agency_cfg) -> tuple[bool, str]:
    """Un account (menzionato in bio) è un'agenzia per categoria Instagram o per la sua bio."""
    if category and category.lower() in {c.lower() for c in agency_cfg.agency_categories}:
        return True, f"categoria Instagram '{category}'"
    words = "|".join(re.escape(k) for k in agency_cfg.agency_bio_keywords)
    match = re.search(rf"\b({words})\b", bio or "", re.IGNORECASE)
    if match:
        return True, f"bio con '{match.group(1)}'"
    return False, f"categoria {category or 'assente'}, bio senza segnali da agenzia"
