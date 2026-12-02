"""Pagina del link in bio (Linktree, sito personale…) → email e link con il loro testo (spec §6).

Un solo GET, niente JavaScript, niente link seguiti. Le email si cercano nei mailto e nel testo
visibile, non negli script (dove finiscono indirizzi tecnici di servizi terzi).
"""

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from gtm import web
from gtm.agency import bio_rules

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")


def crawl(http: httpx.Client, url: str, generic: list[str]) -> dict:
    try:
        final, html = web.get(http, url)
    except (httpx.HTTPError, ValueError) as e:
        return {"url": url, "error": f"{type(e).__name__}: {e}"[:200]}
    mailtos = " ".join(
        (a.attributes.get("href") or "")[7:] for a in HTMLParser(html).css("a[href^='mailto:']")
    )
    skip = {g.lower() for g in generic}
    found = [
        e
        for e in bio_rules.emails(f"{mailtos} {web.text(html)}")
        if not e.endswith(IMAGE_SUFFIXES) and bio_rules.domain(e) not in skip
    ]
    return {"url": url, "final_url": final, "emails": found, "links": web.links(html, final)[:200]}
