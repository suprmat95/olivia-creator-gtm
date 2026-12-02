"""Stage `agency`: enriched → agency_checked | excluded (spec §5, CLAUDE.md § Filtro agenzia).

Segnali forti (→ represented → excluded), tutti verificati:
- handle in un roster;
- @menzione in bio di un account da agenzia (categoria o bio; cache in `accounts`);
- email (bio o link in bio) su un dominio classificato come agenzia;
- link "Management/Booking" nel link in bio verso un dominio di agenzia.
Parola di management + contatto non verificato come agenzia → unknown con l'evidenza (decisione M2).
independent: email su provider personale o sul dominio del creator. Altrimenti unknown.
"""

import json
import sqlite3
from collections import Counter

from openai import OpenAIError

from gtm import apify, db, web
from gtm.agency import bio_rules, domains, linkinbio, roster
from gtm.config import Config
from gtm.enrich import contacts


def classify_accounts(conn, cfg: Config, handles: list[str], *, dry_run, client, raw_dir):
    """Profilo (senza about) degli account menzionati non ancora in cache → `accounts`."""
    actors = cfg.sources.apify.actors
    out = db.Outcome()
    cap = actors["profile"].max_items
    for i in range(0, len(handles), cap):
        batch = handles[i : i + cap]
        try:
            result = apify.run_actor(
                actors, "profile", {"usernames": batch, "includeAboutSection": False},
                dry_run=dry_run, max_items=len(batch), client=client, raw_dir=raw_dir,
            )  # fmt: skip
        except RuntimeError as e:
            out.errors.append(str(e))
            continue
        out.apify_cost_usd += result.cost_usd
        if dry_run:
            out.plan.append(
                f"account menzionati in bio da controllare: {len(batch)}, "
                f"~{result.cost_usd:.2f} USD (stima con about; senza costa meno)"
            )
            continue
        seen = set()
        for item in result.items:
            handle = (item.get("username") or "").lower()
            if not handle:
                continue
            seen.add(handle)
            if item.get("error"):
                is_agency, category, evidence = False, None, "profilo non trovato"
            else:
                category = item.get("businessCategoryName")
                is_agency, evidence = bio_rules.account_is_agency(
                    category, item.get("biography"), cfg.agency
                )
            conn.execute(
                "INSERT OR IGNORE INTO accounts (handle, is_agency, category, evidence, source) "
                "VALUES (?, ?, ?, ?, 'profile')",
                (handle, is_agency, category, evidence),
            )
        conn.commit()
    return out


def assess(conn, c: sqlite3.Row, cfg: Config, domain_verdict) -> tuple[str, str, str]:
    """(agency_status, fonte, evidenza). `domain_verdict(dominio)` → (agenzia?, evidenza)."""
    a = cfg.agency
    handle = c["handle"]

    hit = roster.hit(conn, handle, a.roster_max_age_days)
    if hit:
        return "represented", "roster", f"nel roster di {hit['agency']} ({hit['source_url']})"

    for mentioned in bio_rules.mentions(c["bio"], handle):
        acc = conn.execute(
            "SELECT is_agency, evidence FROM accounts WHERE handle = ?", (mentioned,)
        ).fetchone()
        if acc and acc["is_agency"]:
            return "represented", "bio_mention", f"la bio menziona @{mentioned}: {acc['evidence']}"

    page = json.loads(c["link_page"]) if c["link_page"] else {}
    generic = {g.lower() for g in a.generic_domains}
    found = [(e, "bio") for e in bio_rules.emails(c["bio"])]
    found += [(e, "link in bio") for e in page.get("emails", [])]
    extra = json.loads(c["contacts"]) if c["contacts"] else {}
    found += [(e["email"], contacts.label(e["source"])) for e in extra.get("emails", [])]
    first_seen = {}  # stessa email da più fonti: vale la prima (bio, poi link in bio, poi actor)
    for email, where in found:
        first_seen.setdefault(email, where)
    found = list(first_seen.items())
    independent = unverified = None
    for email, where in found:
        dom = bio_rules.domain(email)
        if dom in generic:
            continue
        if bio_rules.is_personal(email, a.personal_email_providers):
            independent = independent or ("personal_email", f"{email} ({where})")
        elif bio_rules.own_domain(dom, handle, c["full_name"], c["external_url"]):
            independent = independent or ("own_domain", f"{email} ({where})")
        else:
            is_agency, evidence = domain_verdict(dom)
            if is_agency:
                return "represented", "email_domain", f"{email} ({where}): {evidence}"
            if is_agency is None:  # sito irraggiungibile o vuoto: non si sa chi c'è dietro
                unverified = unverified or f"{email} ({where}): dominio {dom} non verificato"

    for link in linkinbio.management_links(page, a.management_keywords, a.generic_domains):
        is_agency, evidence = domain_verdict(web.host(link["url"]))
        if is_agency:
            return "represented", "link_management", f"'{link['text']}' → {link['url']}: {evidence}"

    for word, contact in bio_rules.management_contacts(c["bio"], handle, a.management_keywords):
        email = not contact.startswith("@")
        if email and (
            bio_rules.is_personal(contact, a.personal_email_providers)
            or bio_rules.own_domain(
                bio_rules.domain(contact), handle, c["full_name"], c["external_url"]
            )
        ):
            continue  # "booking: io@gmail.com" è il creator stesso
        return (
            "unknown",
            "bio_management",
            (f"'{word}' seguito da {contact}: contatto non verificato come agenzia"),
        )

    if unverified:  # un'email aziendale non verificata pesa più di una gmail: si chiede
        return "unknown", "unverified_domain", unverified
    if independent:
        return "independent", *independent
    return "unknown", "none", "nessun segnale"


def check(
    conn: sqlite3.Connection,
    cfg: Config,
    *,
    run_id: int | None,
    limit: int | None = None,
    dry_run: bool = False,
    http=None,
    llm=None,
    client=None,
    raw_dir=None,
    recheck: bool = False,
) -> db.Outcome:
    """`recheck`: rimette in coda anche i creator già controllati (es. dopo email nuove)."""
    statuses = ("enriched", "agency_checked") if recheck else ("enriched",)
    rows = conn.execute(
        f"SELECT * FROM creators WHERE status IN ({','.join('?' * len(statuses))}) "
        "ORDER BY id LIMIT ?",
        (*statuses, limit or -1),
    ).fetchall()
    if recheck and not dry_run:
        for c in rows:
            db.advance(conn, c["id"], "agency_checked", "enriched")
        conn.commit()
        rows = [
            conn.execute("SELECT * FROM creators WHERE id = ?", (c["id"],)).fetchone() for c in rows
        ]
    out = db.Outcome(n_in=len(rows))

    mentioned = sorted({m for c in rows for m in bio_rules.mentions(c["bio"], c["handle"])})
    new = [m for m in mentioned if not conn.execute(
        "SELECT 1 FROM accounts WHERE handle = ?", (m,)).fetchone()]  # fmt: skip
    accounts = classify_accounts(conn, cfg, new, dry_run=dry_run, client=client, raw_dir=raw_dir)
    out.apify_cost_usd += accounts.apify_cost_usd
    out.errors += accounts.errors
    out.plan += accounts.plan

    to_classify: set[str] = set()

    def domain_verdict(dom: str) -> tuple[bool | None, str | None]:
        nonlocal llm
        row = domains.cached(conn, dom)
        if row:
            return bool(row["is_agency"]), f"dominio di agenzia ('{row['evidence']}')"
        if dry_run:
            to_classify.add(dom)
            return None, None
        if llm is None:
            try:
                llm = domains.default_llm()
            except OpenAIError as e:  # es. OPENAI_API_KEY mancante: il dominio resta da decidere
                out.errors.append(
                    f"{dom}: LLM non disponibile ({type(e).__name__}), non classificato"
                )
                return None, None
        is_agency, cost, error = domains.classify(conn, dom, cfg=cfg, http=http, llm=llm)
        out.llm_cost_usd += cost
        if error:
            out.errors.append(error)
        row = domains.cached(conn, dom)
        return is_agency, (f"dominio di agenzia ('{row['evidence']}')" if row else None)

    preview = Counter()
    for c in rows:
        status, source, evidence = assess(conn, c, cfg, domain_verdict)
        preview[f"{status} ({source})"] += 1
        if dry_run:
            continue
        payload = json.dumps({"source": source, "text": evidence}, ensure_ascii=False)
        if status == "represented":
            db.exclude(
                conn, c["id"], "enriched", f"agency_{source}", evidence,
                agency_status="represented", agency_evidence=payload,
            )  # fmt: skip
            out.n_excluded += 1
        else:
            db.advance(
                conn, c["id"], "enriched", "agency_checked",
                agency_status=status, agency_evidence=payload,
            )  # fmt: skip
            out.n_out += 1
        conn.commit()
    if dry_run:
        out.plan.append(f"domini da classificare con l'LLM: {len(to_classify)}")
        out.plan += [f"con i dati in cache: {k} {n}" for k, n in sorted(preview.items())]
    return out
