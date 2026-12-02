"""Stage `enrich`: prefiltered → enriched (spec §6).

Ultimi post, pagina del link in bio, email del pulsante contatti (actor `contacts`).

Con `handles` è un controllo a mano: scarica anche il profilo e non cambia lo status.
"""

import json
import sqlite3

from gtm import db
from gtm.config import Config
from gtm.enrich import bio_crawler, contacts, posts, profile
from gtm.lang import language


def enrich(
    conn: sqlite3.Connection,
    cfg: Config,
    *,
    run_id: int | None,
    limit: int | None = None,
    dry_run: bool = False,
    handles: list[str] | None = None,
    http=None,
    client=None,
    raw_dir=None,
) -> db.Outcome:
    actors = cfg.sources.apify.actors
    out = db.Outcome()
    if handles is None:
        todo = [
            r["handle"]
            for r in conn.execute(
                "SELECT handle FROM creators WHERE status = 'prefiltered' ORDER BY id LIMIT ?",
                (limit or -1,),
            )
        ]
    else:
        known = [h for h in handles if conn.execute(
            "SELECT 1 FROM creators WHERE handle = ?", (h,)).fetchone()]  # fmt: skip
        out.errors += [f"{h}: non è tra i creator scoperti" for h in handles if h not in known]
        todo = known[:limit]
        ld = cfg.filters.language_detection
        p = profile.fetch(
            conn, actors, todo, dry_run=dry_run, client=client, raw_dir=raw_dir,
            detect=lambda text: language(text, min_chars=ld.min_chars, min_prob=ld.min_prob),
        )  # fmt: skip
        out.apify_cost_usd += p.apify_cost_usd
        out.errors += p.errors
        out.plan += p.plan
    out.n_in = len(todo)

    q = posts.fetch(
        conn, actors, todo, cfg.filters.posts_per_creator,
        dry_run=dry_run, client=client, raw_dir=raw_dir,
    )  # fmt: skip
    out.apify_cost_usd += q.apify_cost_usd
    out.errors += q.errors
    out.plan += q.plan

    c = contacts.fetch(conn, actors, todo, dry_run=dry_run, client=client, raw_dir=raw_dir)
    out.apify_cost_usd += c.apify_cost_usd
    out.errors += c.errors
    out.plan += c.plan

    pending = [
        r
        for h in todo
        for r in conn.execute(
            "SELECT id, external_url FROM creators WHERE handle = ? "
            "AND external_url IS NOT NULL AND link_page IS NULL",
            (h,),
        )
    ]
    generic = cfg.agency.generic_domains
    if dry_run:
        fallback = actors[bio_crawler.ACTOR]
        out.plan.append(f"link in bio da leggere: {len(pending)} (gratis)")
        out.plan.append(
            f"se bloccati (403): {fallback.id}, ~{fallback.price_per_item_usd} USD l'uno"
        )
        return out
    pages = {r["id"]: bio_crawler.crawl(http, r["external_url"], generic) for r in pending}
    blocked = [r["external_url"] for r in pending if bio_crawler.is_blocked(pages[r["id"]])]
    rescued, via = bio_crawler.via_actor(blocked, actors, generic, dry_run=False,
                                         client=client, raw_dir=raw_dir)  # fmt: skip
    out.apify_cost_usd += via.apify_cost_usd
    out.errors += via.errors
    for r in pending:
        page = rescued.get(r["external_url"], pages[r["id"]])
        conn.execute(
            "UPDATE creators SET link_page = ? WHERE id = ?",
            (json.dumps(page, ensure_ascii=False), r["id"]),
        )
    conn.commit()

    if handles is not None:
        out.n_out = q.n_out
        return out
    for h in todo:
        ready = conn.execute(
            "SELECT id FROM creators c WHERE handle = ? "
            "AND EXISTS (SELECT 1 FROM posts p WHERE p.creator_id = c.id) "
            "AND (external_url IS NULL OR link_page IS NOT NULL) AND contacts IS NOT NULL",
            (h,),
        ).fetchone()
        if ready and db.advance(conn, ready["id"], "prefiltered", "enriched"):
            out.n_out += 1
    conn.commit()
    return out
