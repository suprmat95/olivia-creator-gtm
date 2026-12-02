"""Profilo Instagram → `creators` (spec §6).

Verificato in M1: l'actor non restituisce l'email business né i related profiles.
"""

import sqlite3

from gtm import apify, db
from gtm.config import Actor

ACTOR = "profile"


def parse(item: dict) -> dict | None:
    """Item dell'actor → colonne di `creators`. None per i profili non trovati."""
    if item.get("error") or not item.get("username"):
        return None
    latest = [p["timestamp"] for p in item.get("latestPosts") or [] if p.get("timestamp")]
    return {
        "ig_user_id": item.get("id"),
        "full_name": item.get("fullName"),
        "bio": item.get("biography"),
        "category": item.get("businessCategoryName"),
        "followers": item.get("followersCount"),
        "following": item.get("followsCount"),
        "posts_count": item.get("postsCount"),
        "external_url": item.get("externalUrl"),
        "is_business": item.get("isBusinessAccount"),
        "is_verified": item.get("verified"),
        "last_post_at": max(latest, default=None),
    }


def fetch(
    conn: sqlite3.Connection,
    actors: dict[str, Actor],
    handles: list[str],
    *,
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
        found = set()
        for item in result.items:
            row = parse(item)
            if row is None:
                continue
            handle = item["username"].lower()
            sets = ", ".join(f"{k} = ?" for k in row)
            try:
                conn.execute(
                    f"UPDATE creators SET {sets} WHERE handle = ?", (*row.values(), handle)
                )
            except sqlite3.IntegrityError as e:  # es. stesso id IG di un altro handle (rinominato)
                out.errors.append(f"{handle}: {e}")
                continue
            found.add(handle)
        out.n_out += len(found)
        out.errors += [f"{h}: profilo non trovato" for h in batch if h not in found]
        conn.commit()
    return out
