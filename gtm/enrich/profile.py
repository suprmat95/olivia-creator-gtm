"""Profilo Instagram → `creators` (spec §4, §6). Lo scarica il prefilter.

Verificato in M1: l'actor non restituisce l'email business né i related profiles; con la sezione
about restituisce il paese (o "Not shared").
"""

import sqlite3
from collections.abc import Callable

from gtm import apify, db
from gtm.config import Actor

ACTOR = "profile"
NOT_FOUND = "profilo non trovato"  # suffisso dell'errore "<handle>: profilo non trovato"

Detect = Callable[[str | None], str | None]


def parse(item: dict, detect: Detect = lambda text: None) -> dict | None:
    """Item dell'actor → colonne di `creators`. None per i profili non trovati.

    La lingua si ricava da bio + caption dei 12 `latestPosts`, che arrivano gratis col profilo."""
    if item.get("error") or not item.get("username"):
        return None
    latest = item.get("latestPosts") or []
    country = (item.get("about") or {}).get("country")
    captions = " ".join(p.get("caption") or "" for p in latest)
    return {
        "ig_user_id": item.get("id"),
        "full_name": item.get("fullName"),
        "bio": item.get("biography"),
        "category": item.get("businessCategoryName"),
        "followers": item.get("followersCount"),
        "following": item.get("followsCount"),
        "posts_count": item.get("postsCount"),
        "external_url": item.get("externalUrl") or None,  # l'actor dà "" se non c'è
        "is_business": item.get("isBusinessAccount"),
        "is_verified": item.get("verified"),
        "is_private": item.get("private"),
        "country": None if country in (None, "", "Not shared") else country,
        "language": detect(f"{item.get('biography') or ''} {captions}"),
        "last_post_at": max((p["timestamp"] for p in latest if p.get("timestamp")), default=None),
    }


def ingest(conn: sqlite3.Connection, items: list[dict], detect: Detect) -> tuple[set, list]:
    """Aggiorna i creator con i profili scaricati. Ritorna (handle trovati, errori)."""
    found, errors = set(), []
    for item in items:
        row = parse(item, detect)
        if row is None:
            continue
        handle = item["username"].lower()
        sets = ", ".join(f"{k} = ?" for k in row)
        try:
            conn.execute(f"UPDATE creators SET {sets} WHERE handle = ?", (*row.values(), handle))
        except sqlite3.IntegrityError as e:  # es. stesso id IG di un altro handle (rinominato)
            errors.append(f"{handle}: {e}")
            continue
        found.add(handle)
    conn.commit()
    return found, errors


def fetch(
    conn: sqlite3.Connection,
    actors: dict[str, Actor],
    handles: list[str],
    *,
    detect: Detect,
    dry_run: bool,
    client=None,
    raw_dir=None,
) -> db.Outcome:
    """Scarica i profili non ancora letti (followers NULL), a blocchi di max_items."""
    todo = [
        h
        for h in handles
        if conn.execute(
            "SELECT 1 FROM creators WHERE handle = ? AND followers IS NULL", (h,)
        ).fetchone()
    ]
    out = db.Outcome()
    cap = actors[ACTOR].max_items
    for i in range(0, len(todo), cap):
        batch = todo[i : i + cap]
        try:
            result = apify.run_actor(
                actors, ACTOR, {"usernames": batch},
                dry_run=dry_run, max_items=len(batch), client=client, raw_dir=raw_dir,
            )  # fmt: skip
        except RuntimeError as e:
            out.errors.append(str(e))
            continue
        out.n_in += len(batch)
        out.apify_cost_usd += result.cost_usd
        if dry_run:
            out.plan.append(f"profile: {len(batch)} profili, ~{result.cost_usd:.2f} USD")
            continue
        if not result.cost_settled:
            out.errors.append(f"costo non definitivo per il run {result.run_id}")
        found, errors = ingest(conn, result.items, detect)
        out.n_out += len(found)
        out.errors += errors + [f"{h}: {NOT_FOUND}" for h in batch if h not in found]
    return out
