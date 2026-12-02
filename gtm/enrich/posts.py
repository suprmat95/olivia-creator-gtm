"""Ultimi post di un creator → `posts` (spec §6). Serve dataDetailLevel=detailedData (config):
solo lì l'actor dà view dei reel, productType, paidPartnership e menzioni."""

import json
import sqlite3

from gtm import apify, db
from gtm.config import Actor

ACTOR = "posts"


def _count(value):
    """Instagram restituisce -1 quando like o commenti sono nascosti: non è uno zero."""
    return None if value is None or value < 0 else value


def parse(item: dict) -> dict | None:
    if item.get("error") or not item.get("id") or not item.get("timestamp"):
        return None
    views = item.get("videoPlayCount")
    return {
        "id": item["id"],
        "shortcode": item.get("shortCode"),
        "type": item.get("productType") or item.get("type"),  # clips = reel
        "taken_at": item["timestamp"],
        "caption": item.get("caption"),
        "likes": _count(item.get("likesCount")),
        "comments": _count(item.get("commentsCount")),
        "views": _count(views if views is not None else item.get("videoViewCount")),
        "hashtags": json.dumps(item.get("hashtags") or [], ensure_ascii=False),
        "mentions": json.dumps(item.get("mentions") or [], ensure_ascii=False),
        "tagged": json.dumps(
            [u["username"] for u in item.get("taggedUsers") or [] if u.get("username")]
        ),
        "is_paid_partnership": item.get("paidPartnership"),
    }


def fetch(
    conn: sqlite3.Connection,
    actors: dict[str, Actor],
    handles: list[str],
    per_creator: int,
    *,
    dry_run: bool,
    client=None,
    raw_dir=None,
) -> db.Outcome:
    """Scarica gli ultimi `per_creator` post dei creator che non ne hanno ancora."""
    ids = {
        handle: creator_id
        for handle in handles
        for (creator_id,) in conn.execute(
            "SELECT id FROM creators c WHERE handle = ? "
            "AND NOT EXISTS (SELECT 1 FROM posts p WHERE p.creator_id = c.id)",
            (handle,),
        )
    }
    todo = list(ids)
    out = db.Outcome()
    per_call = max(1, actors[ACTOR].max_items // per_creator)
    for i in range(0, len(todo), per_call):
        batch = todo[i : i + per_call]
        try:
            result = apify.run_actor(
                actors, ACTOR, {"username": batch, "resultsLimit": per_creator},
                dry_run=dry_run, max_items=per_creator * len(batch), client=client, raw_dir=raw_dir,
            )  # fmt: skip
        except RuntimeError as e:
            out.errors.append(str(e))
            continue
        out.n_in += len(batch)
        out.apify_cost_usd += result.cost_usd
        if dry_run:
            out.plan.append(
                f"posts: {len(batch)} creator × {per_creator} post, ~{result.cost_usd:.2f} USD"
            )
            continue
        if not result.cost_settled:
            out.errors.append(f"costo non definitivo per il run {result.run_id}")
        out.n_out += ingest(conn, result.items, ids)
    return out


def requested_handle(item: dict) -> str:
    """Il profilo da cui arriva il post. Nei post in collab `ownerUsername` è l'altro account
    (verificato in M1: 56 post su 1933), quindi conta `inputUrl`."""
    url = (item.get("inputUrl") or "").rstrip("/")
    return (url.rsplit("/", 1)[-1] if url else item.get("ownerUsername") or "").lower()


def ingest(conn: sqlite3.Connection, items: list[dict], ids: dict[str, int]) -> int:
    """Salva i post (upsert) dei creator in `ids` (handle → id). Ritorna quanti creator ne hanno."""
    with_posts = set()
    for item in items:
        row = parse(item)
        creator_id = ids.get(requested_handle(item))
        if row is None or creator_id is None:
            continue
        cols = ["creator_id", *row]
        conn.execute(
            f"INSERT INTO posts ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "
            "ON CONFLICT(id) DO UPDATE SET likes = excluded.likes, "
            "comments = excluded.comments, views = excluded.views, "
            "fetched_at = datetime('now')",
            (creator_id, *row.values()),
        )
        with_posts.add(creator_id)
    conn.commit()
    return len(with_posts)
