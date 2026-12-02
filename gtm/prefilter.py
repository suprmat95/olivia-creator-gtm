"""Stage `prefilter`: discovered → prefiltered | excluded (spec §4).

1. Roster delle agenzie, gratis: chi è in un roster si esclude prima di pagarne il profilo.
2. Profilo con sezione about per chi non ce l'ha ancora (hashtag e menzioni non danno follower).
3. Filtri: account privato, follower, Italia (paese o lingua), attività recente.
Un profilo che non arriva (errore del run) lascia il creator `discovered`: si riprova.
"""

import json
import sqlite3
from collections import Counter
from datetime import UTC, datetime, timedelta

from gtm import db
from gtm.agency import roster
from gtm.config import Config
from gtm.enrich import profile
from gtm.lang import language


def verdict(c: sqlite3.Row, cfg: Config, now: datetime) -> tuple[str, str] | None:
    """(motivo, evidenza) se il creator va escluso, None se passa."""
    f = cfg.filters
    if c["is_private"]:
        return "private", "account privato"
    lo, hi = f.prefilter_followers.min, f.prefilter_followers.max
    if not lo <= (c["followers"] or 0) <= hi:
        return "followers", f"{c['followers']} follower (fascia {lo}–{hi})"
    italian = c["country"] == f.country or c["language"] == f.language
    foreign = c["country"] not in (None, f.country) or c["language"] not in (None, f.language)
    if not italian and foreign:  # segnale straniero e nessuno italiano; tutto incerto → passa
        country, lang = c["country"] or "non dichiarato", c["language"] or "incerta"
        return "not_italian", f"paese {country}, lingua {lang}"
    last = c["last_post_at"]
    limit = now - timedelta(days=f.max_days_since_last_post)
    if not last or datetime.fromisoformat(last.replace("Z", "+00:00")) < limit:
        return "inactive", f"ultimo post: {last or 'nessuno'}"
    return None


def prefilter(
    conn: sqlite3.Connection,
    cfg: Config,
    *,
    run_id: int | None,
    limit: int | None = None,
    dry_run: bool = False,
    client=None,
    raw_dir=None,
    now: datetime | None = None,
) -> db.Outcome:
    now = now or datetime.now(UTC)
    rows = conn.execute(
        "SELECT * FROM creators WHERE status = 'discovered' ORDER BY id LIMIT ?", (limit or -1,)
    ).fetchall()
    out = db.Outcome(n_in=len(rows))
    preview = Counter()

    todo = []
    for c in rows:
        hit = roster.hit(conn, c["handle"], cfg.agency.roster_max_age_days)
        if not hit:
            todo.append(c)
            continue
        preview["escluso: agency_roster"] += 1
        if not dry_run:
            evidence = f"nel roster di {hit['agency']} ({hit['source_url']})"
            db.exclude(
                conn, c["id"], "discovered", "agency_roster", evidence,
                agency_status="represented",
                agency_evidence=json.dumps({"source": "roster", "text": evidence}),
            )  # fmt: skip
            out.n_excluded += 1
    conn.commit()

    ld = cfg.filters.language_detection
    fetched = profile.fetch(
        conn, cfg.sources.apify.actors, [c["handle"] for c in todo],
        detect=lambda text: language(text, min_chars=ld.min_chars, min_prob=ld.min_prob),
        dry_run=dry_run, client=client, raw_dir=raw_dir,
    )  # fmt: skip
    out.apify_cost_usd += fetched.apify_cost_usd
    out.errors += fetched.errors
    out.plan += fetched.plan
    missing = {e.split(":")[0] for e in fetched.errors if e.endswith(profile.NOT_FOUND)}

    for c in todo:
        c = conn.execute("SELECT * FROM creators WHERE id = ?", (c["id"],)).fetchone()
        if c["handle"] in missing:
            preview["escluso: not_found"] += 1
            if not dry_run:
                db.exclude(conn, c["id"], "discovered", "not_found", "profilo non trovato")
                out.n_excluded += 1
            continue
        if c["followers"] is None:
            continue  # profilo non ancora scaricato (dry-run o run fallito)
        v = verdict(c, cfg, now)
        preview[f"escluso: {v[0]}" if v else "passa"] += 1
        if dry_run:
            continue
        if v:
            db.exclude(conn, c["id"], "discovered", *v)
            out.n_excluded += 1
        else:
            db.advance(conn, c["id"], "discovered", "prefiltered")
            out.n_out += 1
    conn.commit()
    if dry_run:
        out.plan += [f"con i dati già presenti: {k} {n}" for k, n in sorted(preview.items())]
    return out
