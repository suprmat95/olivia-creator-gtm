"""Pagina del link in bio (Linktree, sito personale…) → email e link con il loro testo (spec §6).

Un solo GET, niente JavaScript, niente link seguiti. Le email si cercano nei mailto e nel testo
visibile, non negli script (dove finiscono indirizzi tecnici di servizi terzi).
Le pagine che rispondono 403 (Linktree, verificato in M2) passano all'actor Apify `linktree`,
che le legge senza login e restituisce link con titolo ed email nello stesso formato.
"""

from urllib.parse import urlparse

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from gtm import apify, db, web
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


BLOCKED = "403"  # Linktree e simili rispondono 403 a una richiesta senza browser (M2)
ACTOR = "linktree"


def is_blocked(page: dict) -> bool:
    return BLOCKED in (page.get("error") or "")


def _key(url: str) -> str:
    """URL confrontabile: host senza www, percorso senza / finale, niente query, minuscolo."""
    return f"{web.host(url)}{urlparse(url).path.rstrip('/')}".lower()


def from_actor(item: dict, url: str, generic: list[str]) -> dict:
    """Item di memo23/biolink-scraper → stesso formato di crawl()."""
    skip = {g.lower() for g in generic}
    emails = [e.lower() for e in item.get("emails") or [] if e]
    return {
        "url": url,
        "final_url": item.get("profileUrl") or url,
        "emails": sorted({e for e in emails if bio_rules.domain(e) not in skip}),
        "links": [
            {"url": link["url"], "text": " ".join((link.get("title") or "").split())[:120]}
            for link in item.get("links") or []
            if link.get("url")
        ],
        "via": "actor",
    }


def via_actor(urls: list[str], actors, generic, *, dry_run, client=None, raw_dir=None):
    """Pagine bloccate → actor Apify in un'unica chiamata. Ritorna ({url: pagina}, Outcome)."""
    out = db.Outcome()
    if not urls:
        return {}, out
    try:
        result = apify.run_actor(
            actors, ACTOR, {"profileUrls": urls},
            dry_run=dry_run, max_items=len(urls), client=client, raw_dir=raw_dir,
        )  # fmt: skip
    except RuntimeError as e:
        out.errors.append(str(e))
        return {}, out
    out.apify_cost_usd += result.cost_usd
    if dry_run:
        out.plan.append(f"link in bio bloccati, via actor: {len(urls)}, ~{result.cost_usd:.2f} USD")
        return {}, out
    by_key = {_key(item.get("profileUrl") or ""): item for item in result.items}
    pages = {u: from_actor(by_key[_key(u)], u, generic) for u in urls if _key(u) in by_key}
    out.errors += [f"link in bio non letto dall'actor: {u}" for u in urls if u not in pages]
    return pages, out
