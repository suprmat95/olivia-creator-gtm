"""Stage `discover`: una chiamata Apify per (fonte, query), ogni query si scarica una volta sola.

Le fonti restituiscono post (stesso formato per hashtag e menzioni): l'autore del post è il
creator scoperto. Lo scavo verso post più vecchi con i cursori arriva in M6.
"""

import sqlite3

from gtm import apify, db
from gtm.config import Config
from gtm.lang import language
from gtm.sources import competitor, hashtag

SOURCES = (hashtag, competitor)


def discover(
    conn: sqlite3.Connection,
    cfg: Config,
    *,
    run_id: int | None,
    limit: int | None = None,
    dry_run: bool = False,
    client=None,
    raw_dir=None,
) -> db.Outcome:
    """`limit` = massimo di creator nuovi. Ogni chiamata chiede al più tanti post quanti ne mancano,
    quindi non si pagano post che poi verrebbero scartati."""
    actors = cfg.sources.apify.actors
    done = {tuple(row) for row in conn.execute("SELECT source, query FROM source_cursors")}
    brands = set(competitor.queries(cfg))  # gli account dei brand non sono mai creator
    ld = cfg.filters.language_detection

    def italian_or_unknown(item: dict) -> bool:
        # Filtro gratuito (M1): la caption è già scaricata; si scarta solo una lingua certa.
        lang = language(item.get("caption"), min_chars=ld.min_chars, min_prob=ld.min_prob)
        return lang in (None, cfg.filters.language)

    out = db.Outcome()
    kept_all, dropped_all = set(), set()
    remaining = limit
    pending = [(src, q) for src in SOURCES for q in src.queries(cfg) if (src.SOURCE, q) not in done]
    for src, query in pending:
        if remaining is not None and remaining <= 0:
            break
        cap = actors[src.ACTOR].max_items
        n = cap if remaining is None else min(remaining, cap)
        try:
            result = apify.run_actor(
                actors, src.ACTOR, src.run_input(query, n),
                dry_run=dry_run, max_items=n, client=client, raw_dir=raw_dir,
            )  # fmt: skip
        except RuntimeError as e:
            out.errors.append(str(e))
            continue
        out.n_in += 1
        out.apify_cost_usd += result.cost_usd
        if dry_run:
            out.plan.append(f"{src.SOURCE} '{query}': fino a {n} post, ~{result.cost_usd:.2f} USD")
            new = n  # nel piano si assume il caso peggiore: ogni post un creator nuovo
        else:
            if not result.cost_settled:
                out.errors.append(f"costo non definitivo per il run {result.run_id}")
            new, kept, dropped = ingest(
                conn, result.items, src.SOURCE, query, run_id,
                skip=brands, keep=italian_or_unknown,
            )  # fmt: skip
            out.n_out += new
            kept_all |= kept
            dropped_all |= dropped
        if remaining is not None:
            remaining -= new
    out.n_excluded = len(dropped_all - kept_all)  # autori scartati per lingua, una volta sola
    return out


def ingest(
    conn: sqlite3.Connection,
    items: list[dict],
    source: str,
    query: str,
    run_id,
    skip=frozenset(),
    keep=lambda item: True,
) -> tuple[int, set[str], set[str]]:
    """Autori dei post → creators + source_hits; segna la query come scaricata.

    Gli handle in `skip` (account dei brand) non diventano creator; i post per cui `keep` è falso
    (caption non italiana) non contano. Ritorna (creator nuovi, autori tenuti, autori scartati)."""
    new, kept, dropped = 0, set(), set()
    for item in items:
        handle = (item.get("ownerUsername") or "").lower()
        if not handle or handle in skip:  # item di errore, o post di un brand
            continue
        if not keep(item):
            dropped.add(handle)
            continue
        kept.add(handle)
        creator_id, is_new = db.add_creator(
            conn, handle, item.get("ownerId"), item.get("ownerFullName")
        )
        new += is_new
        conn.execute(
            "INSERT OR IGNORE INTO source_hits "
            "(creator_id, source, query, post_id, post_taken_at, run_id) VALUES (?, ?, ?, ?, ?, ?)",
            (creator_id, source, query, item.get("id") or "", item.get("timestamp"), run_id),
        )
    conn.execute(
        "INSERT INTO source_cursors (source, query, last_run_at) VALUES (?, ?, datetime('now')) "
        "ON CONFLICT DO UPDATE SET last_run_at = excluded.last_run_at",
        (source, query),
    )
    conn.commit()
    return new, kept, dropped
