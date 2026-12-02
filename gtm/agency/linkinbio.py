"""Link della pagina "link in bio" che portano a un management (spec §5).

Un link conta se il testo è una parola di management ("Management", "Booking"…) e punta a un altro
dominio non generico. Se quel dominio sia un'agenzia lo decide domains.py.
"""

import re

from gtm import web


def management_links(page: dict | None, keywords: list[str], generic: list[str]) -> list[dict]:
    if not page or not page.get("links"):
        return []
    kw = re.compile(r"\b(" + "|".join(re.escape(k) for k in keywords) + r")\b", re.IGNORECASE)
    home = web.host(page.get("final_url") or page.get("url") or "")
    skip = {g.lower() for g in generic} | {home}
    return [
        link
        for link in page["links"]
        if kw.search(link.get("text") or "") and web.host(link["url"]) not in skip
    ]
