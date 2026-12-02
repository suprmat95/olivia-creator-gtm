"""Roster delle agenzie → `agency_roster` (talent) e `accounts` (account delle agenzie stesse).

Si legge l'HTML senza JavaScript. Se gli handle stanno nelle pagine dei singoli talent si segue un
livello di link (`talent_pages`). Nelle pagine dei talent contano solo i link a Instagram: una
@menzione nel testo può essere un brand o un altro creator.
"""

import re
import sqlite3
import time

import httpx

from gtm import db, web
from gtm.agency import bio_rules
from gtm.config import AgencySite

IG_LINK = re.compile(r"instagram\.com/([A-Za-z0-9_.]{2,30})/?(?=[\"'?#\s<])", re.IGNORECASE)
NOT_PROFILES = {"p", "reel", "reels", "explore", "stories", "accounts", "tv", "about", "direct"}
DELAY_SECS = 1.0  # una richiesta al secondo verso lo stesso sito
MAX_PAGES = 200


def instagram_links(html: str) -> set[str]:
    return {h.lower().rstrip(".") for h in IG_LINK.findall(html)} - NOT_PROFILES


def scrape(conn: sqlite3.Connection, site: AgencySite, http: httpx.Client, *, dry_run: bool):
    out = db.Outcome(n_in=1)
    if dry_run:
        follow = (
            f", poi le schede che corrispondono a {site.talent_pages}" if site.talent_pages else ""
        )
        out.plan.append(f"roster {site.name}: {site.roster_url}{follow}")
        return out
    try:
        final, html = web.get(http, site.roster_url)
    except (httpx.HTTPError, ValueError) as e:
        out.errors.append(f"{site.name}: {type(e).__name__}: {e}")
        return out

    own = {h.lower() for h in site.own_handles}
    talents: dict[str, str] = {}
    if site.talent_pages:
        pattern = re.compile(site.talent_pages)
        pages = [
            link["url"]
            for link in web.links(html, final)
            if web.host(link["url"]) == web.host(final) and pattern.search(link["url"])
        ]
        for url in pages[:MAX_PAGES]:
            time.sleep(DELAY_SECS)
            try:
                _, page = web.get(http, url)
            except (httpx.HTTPError, ValueError) as e:
                out.errors.append(f"{site.name}: {url}: {type(e).__name__}")
                continue
            for handle in instagram_links(page) - own:
                talents.setdefault(handle, url)
    else:
        found = instagram_links(html) | set(bio_rules.mentions(web.text(html)))
        talents = {handle: final for handle in found - own}

    for handle, url in talents.items():
        conn.execute(
            "INSERT INTO agency_roster (handle, agency, source_url) VALUES (?, ?, ?) "
            "ON CONFLICT (handle, agency) DO UPDATE SET last_seen_at = datetime('now'), "
            "source_url = excluded.source_url",
            (handle, site.name, url),
        )
    for handle in own:
        conn.execute(
            "INSERT INTO accounts (handle, is_agency, evidence, source) VALUES (?, 1, ?, 'roster') "
            "ON CONFLICT (handle) DO UPDATE SET is_agency = 1, evidence = excluded.evidence, "
            "source = 'roster', checked_at = datetime('now')",
            (handle, f"account dell'agenzia {site.name}"),
        )
    conn.commit()
    out.n_out = len(talents)
    if not talents:
        out.errors.append(f"{site.name}: nessun handle trovato (pagina cambiata o in JavaScript?)")
    return out


def hit(conn: sqlite3.Connection, handle: str, max_age_days: int) -> sqlite3.Row | None:
    """Il roster più recente in cui compare l'handle, se visto negli ultimi `max_age_days`."""
    return conn.execute(
        "SELECT agency, source_url FROM agency_roster WHERE handle = ? "
        "AND last_seen_at >= datetime('now', ?) ORDER BY last_seen_at DESC LIMIT 1",
        (handle, f"-{max_age_days} days"),
    ).fetchone()
