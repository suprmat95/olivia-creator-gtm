"""Email del pulsante contatti di Instagram, della bio e del sito (actor `contacts`).

Verificato in M2 su 29 creator: per 5 casi di controllo su 5 la stessa email che avevamo; per 11
dei 24 creator senza segnali un'email nuova, quasi sempre dal pulsante contatti. L'email del
pulsante (`igPublicEmail`) è l'"email business" della spec. Le email dei brand linkati nel Linktree
sono escluse dalla config; telefoni e WhatsApp non si salvano.
"""

import json
import sqlite3

from gtm import apify, db
from gtm.config import Actor

ACTOR = "contacts"
LABELS = {"contact_button": "pulsante contatti", "bio": "bio", "website": "sito"}


def parse(item: dict) -> tuple[str | None, dict]:
    """Item dell'actor → (email del pulsante contatti, {"emails": [{"email", "source"}]})."""
    button = (item.get("igPublicEmail") or "").strip().lower() or None
    sources = item.get("emailSources") or []
    found = []
    for i, email in enumerate(item.get("emails") or []):
        email = (email or "").strip().lower()
        if not email:
            continue
        source = (sources[i] if i < len(sources) else None) or item.get("emailSource")
        if not source:
            source = "contact_button" if email == button else "sconosciuta"
        found.append({"email": email, "source": source})
    if button and button not in {f["email"] for f in found}:
        found.insert(0, {"email": button, "source": "contact_button"})
    return button, {"emails": found}


def label(source: str) -> str:
    return LABELS.get(source, source)


def ingest(conn: sqlite3.Connection, items: list[dict], requested: list[str]) -> int:
    """Salva i contatti dei creator richiesti; chi manca dall'output resta senza email (non si
    riprova). Ritorna quanti hanno almeno un'email."""
    by_handle = {(i.get("username") or "").lower(): i for i in items}
    with_email = 0
    for handle in requested:
        item = by_handle.get(handle)
        button, found = parse(item) if item else (None, {"emails": [], "missing": True})
        with_email += bool(found["emails"])
        conn.execute(
            "UPDATE creators SET business_email = ?, contacts = ? WHERE handle = ?",
            (button, json.dumps(found, ensure_ascii=False), handle),
        )
    conn.commit()
    return with_email


def fetch(
    conn: sqlite3.Connection,
    actors: dict[str, Actor],
    handles: list[str],
    *,
    dry_run: bool,
    client=None,
    raw_dir=None,
) -> db.Outcome:
    """Contatti dei creator che non li hanno ancora (`contacts` NULL), a blocchi di max_items."""
    todo = [
        h
        for h in handles
        if conn.execute(
            "SELECT 1 FROM creators WHERE handle = ? AND contacts IS NULL", (h,)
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
        out.apify_cost_usd += result.cost_usd
        if dry_run:
            out.plan.append(f"contatti: {len(batch)} creator, ~{result.cost_usd:.2f} USD")
            continue
        if not result.cost_settled:
            out.errors.append(f"costo non definitivo per il run {result.run_id}")
        out.n_out += ingest(conn, result.items, batch)
    return out
