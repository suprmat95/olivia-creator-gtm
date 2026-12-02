"""Schema SQLite, migrazioni e helper di status.

La status machine la impone il DB: un trigger rifiuta ogni cambio di status che non
sta in `status_transitions`. Una transizione nuova si aggiunge con una migrazione.
"""

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from gtm.config import ROOT

DB_PATH = ROOT / "data" / "leads.db"

V1 = """
CREATE TABLE status_transitions (
  from_status TEXT NOT NULL,
  to_status   TEXT NOT NULL,
  PRIMARY KEY (from_status, to_status)
);
INSERT INTO status_transitions VALUES
  ('discovered', 'prefiltered'), ('discovered', 'excluded'),
  ('prefiltered', 'enriched'),
  ('enriched', 'agency_checked'), ('enriched', 'excluded'),
  ('agency_checked', 'measured'),
  ('measured', 'classified'),
  ('classified', 'scored'),
  ('scored', 'shortlisted'), ('scored', 'parked'),
  ('shortlisted', 'synced');

CREATE TABLE runs (
  id INTEGER PRIMARY KEY,
  stage TEXT NOT NULL,
  started_at TEXT NOT NULL DEFAULT (datetime('now')),
  finished_at TEXT,
  n_in INTEGER NOT NULL DEFAULT 0,
  n_out INTEGER NOT NULL DEFAULT 0,
  n_excluded INTEGER NOT NULL DEFAULT 0,
  apify_cost_usd REAL NOT NULL DEFAULT 0,
  llm_cost_usd REAL NOT NULL DEFAULT 0,
  errors TEXT                                    -- JSON array
);

CREATE TABLE creators (
  id INTEGER PRIMARY KEY,
  handle TEXT NOT NULL UNIQUE COLLATE NOCASE,
  ig_user_id TEXT UNIQUE,
  status TEXT NOT NULL DEFAULT 'discovered' CHECK (status IN (
    'discovered', 'prefiltered', 'enriched', 'agency_checked', 'measured',
    'classified', 'scored', 'shortlisted', 'parked', 'synced', 'excluded')),
  status_changed_at TEXT NOT NULL DEFAULT (datetime('now')),
  first_seen_at TEXT NOT NULL DEFAULT (datetime('now')),
  full_name TEXT,
  bio TEXT,
  category TEXT,
  followers INTEGER,
  following INTEGER,
  posts_count INTEGER,
  business_email TEXT,
  external_url TEXT,
  is_business INTEGER,
  is_verified INTEGER,
  language TEXT,
  last_post_at TEXT,
  agency_status TEXT CHECK (agency_status IN ('represented', 'independent', 'unknown')),
  agency_evidence TEXT,                          -- JSON {source, text}
  exclude_reason TEXT,
  exclude_evidence TEXT,
  CHECK (status <> 'excluded' OR (exclude_reason IS NOT NULL AND exclude_evidence IS NOT NULL)),
  CHECK (agency_status IS NULL OR agency_status = 'unknown' OR agency_evidence IS NOT NULL)
);
CREATE INDEX creators_status ON creators(status);

CREATE TRIGGER creators_status_transition
BEFORE UPDATE OF status ON creators
WHEN NEW.status <> OLD.status AND NOT EXISTS (
  SELECT 1 FROM status_transitions WHERE from_status = OLD.status AND to_status = NEW.status)
BEGIN
  SELECT RAISE(ABORT, 'invalid status transition');
END;

CREATE TABLE source_hits (
  id INTEGER PRIMARY KEY,
  creator_id INTEGER NOT NULL REFERENCES creators(id) ON DELETE CASCADE,
  source TEXT NOT NULL CHECK (source IN ('hashtag', 'competitor', 'related')),
  query TEXT NOT NULL,                           -- hashtag, brand o handle seed
  post_id TEXT NOT NULL DEFAULT '',              -- post che ha portato alla scoperta
  post_taken_at TEXT,                            -- concorrenti: data della collaborazione
  run_id INTEGER REFERENCES runs(id),
  found_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (creator_id, source, query, post_id)
);

CREATE TABLE source_cursors (
  source TEXT NOT NULL,
  query TEXT NOT NULL,
  state TEXT,                                    -- JSON, semantica definita in M6
  last_run_at TEXT,
  PRIMARY KEY (source, query)
);

CREATE TABLE posts (
  id TEXT PRIMARY KEY,                           -- id Instagram del post
  creator_id INTEGER NOT NULL REFERENCES creators(id) ON DELETE CASCADE,
  shortcode TEXT,
  type TEXT,                                     -- come lo restituisce l'actor
  taken_at TEXT NOT NULL,
  caption TEXT,
  likes INTEGER,
  comments INTEGER,
  views INTEGER,
  hashtags TEXT,                                 -- JSON array
  mentions TEXT,                                 -- JSON array
  tagged TEXT,                                   -- JSON array
  is_paid_partnership INTEGER,                   -- se l'actor lo restituisce (M1)
  fetched_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX posts_creator ON posts(creator_id, taken_at);

-- Solo aggregati: niente testo dei commenti, niente autori.
CREATE TABLE comments_sample (
  creator_id INTEGER NOT NULL REFERENCES creators(id) ON DELETE CASCADE,
  fetched_at TEXT NOT NULL,
  n_comments INTEGER NOT NULL,
  n_posts INTEGER NOT NULL,
  emoji_only_share REAL,
  generic_share REAL,
  italian_share REAL,
  repeat_commenter_share REAL,
  PRIMARY KEY (creator_id, fetched_at)
);

CREATE TABLE snapshots (
  creator_id INTEGER NOT NULL REFERENCES creators(id) ON DELETE CASCADE,
  taken_at TEXT NOT NULL,
  followers INTEGER,
  following INTEGER,
  posts_count INTEGER,
  profile_hash TEXT,                             -- bio+email+link: cambia → ricontrollo agenzia
  metrics TEXT,                                  -- JSON (M3)
  PRIMARY KEY (creator_id, taken_at)
);

CREATE TABLE agency_roster (
  handle TEXT NOT NULL COLLATE NOCASE,
  agency TEXT NOT NULL,
  source_url TEXT NOT NULL,
  first_seen_at TEXT NOT NULL DEFAULT (datetime('now')),
  last_seen_at TEXT NOT NULL DEFAULT (datetime('now')),
  PRIMARY KEY (handle, agency)
);

CREATE TABLE domains (
  domain TEXT PRIMARY KEY COLLATE NOCASE,
  is_agency INTEGER NOT NULL CHECK (is_agency IN (0, 1)),
  evidence TEXT NOT NULL,
  classified_by TEXT NOT NULL,                   -- 'llm:<modello>@<prompt>' | 'manual'
  classified_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE classifications (
  id INTEGER PRIMARY KEY,
  creator_id INTEGER NOT NULL REFERENCES creators(id) ON DELETE CASCADE,
  model TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  output TEXT NOT NULL,                          -- JSON validato, campi non provati già scartati
  cost_usd REAL NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE scores (
  id INTEGER PRIMARY KEY,
  creator_id INTEGER NOT NULL REFERENCES creators(id) ON DELETE CASCADE,
  classification_id INTEGER NOT NULL REFERENCES classifications(id) ON DELETE CASCADE,
  config_version TEXT NOT NULL,                  -- hash di scoring.yaml
  prompt_version TEXT NOT NULL,
  components TEXT NOT NULL,                      -- JSON: punti per componente e penalità
  total REAL NOT NULL,
  run_id INTEGER REFERENCES runs(id),
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE outreach (
  id INTEGER PRIMARY KEY,
  creator_id INTEGER NOT NULL UNIQUE REFERENCES creators(id) ON DELETE CASCADE,
  channel TEXT CHECK (channel IN ('dm', 'email')),
  draft TEXT NOT NULL,
  hook_post_id TEXT,
  model TEXT NOT NULL,
  prompt_version TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  sheet_status TEXT,                             -- colonne umane: lette dallo Sheet, mai scritte lì
  contacted_at TEXT,
  replied_at TEXT
);

-- Bozza, rivista in M7. Niente cascade: purge non può cancellare chi ha un codice.
CREATE TABLE codes (
  code TEXT PRIMARY KEY COLLATE NOCASE,
  creator_id INTEGER NOT NULL REFERENCES creators(id),
  assigned_at TEXT NOT NULL
);

-- Bozza, rivista in M7.
CREATE TABLE conversions (
  id INTEGER PRIMARY KEY,
  code TEXT NOT NULL REFERENCES codes(code),
  external_id TEXT NOT NULL,
  event TEXT NOT NULL CHECK (event IN ('redeem', 'trial', 'subscribe', 'renew', 'refund')),
  occurred_at TEXT NOT NULL,
  amount_net REAL,
  currency TEXT,
  imported_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (external_id, event)
);
"""

# M2: paese e account privato dal profilo, pagina del link in bio, cache degli account
# menzionati/agenzie, e minimizzazione degli esclusi imposta dal DB.
V2 = """
ALTER TABLE creators ADD COLUMN country TEXT;              -- sezione about; NULL = non dichiarato
ALTER TABLE creators ADD COLUMN is_private INTEGER;
ALTER TABLE creators ADD COLUMN link_page TEXT;            -- JSON: final_url, emails, links, error

CREATE TABLE accounts (
  handle TEXT PRIMARY KEY COLLATE NOCASE,
  is_agency INTEGER NOT NULL CHECK (is_agency IN (0, 1)),
  category TEXT,
  evidence TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('roster', 'profile')),
  checked_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Qualunque percorso porti a `excluded` lascia solo handle, id IG, motivo, evidenza e date.
CREATE TRIGGER creators_minimize_excluded
AFTER UPDATE OF status ON creators
WHEN NEW.status = 'excluded'
BEGIN
  UPDATE creators SET
    full_name = NULL, bio = NULL, category = NULL, followers = NULL, following = NULL,
    posts_count = NULL, business_email = NULL, external_url = NULL, is_business = NULL,
    is_verified = NULL, language = NULL, last_post_at = NULL, country = NULL,
    is_private = NULL, link_page = NULL
  WHERE id = NEW.id;
  DELETE FROM posts WHERE creator_id = NEW.id;
  DELETE FROM snapshots WHERE creator_id = NEW.id;
  DELETE FROM comments_sample WHERE creator_id = NEW.id;
END;
"""

# Email del pulsante contatti e delle altre fonti (actor `contacts`), e ricontrollo agenzia:
# un creator già controllato può tornare `enriched` quando arrivano dati nuovi.
V3 = """
ALTER TABLE creators ADD COLUMN contacts TEXT;   -- JSON: {"emails": [{"email", "source"}]}
INSERT INTO status_transitions VALUES ('agency_checked', 'enriched');

DROP TRIGGER creators_minimize_excluded;
CREATE TRIGGER creators_minimize_excluded
AFTER UPDATE OF status ON creators
WHEN NEW.status = 'excluded'
BEGIN
  UPDATE creators SET
    full_name = NULL, bio = NULL, category = NULL, followers = NULL, following = NULL,
    posts_count = NULL, business_email = NULL, external_url = NULL, is_business = NULL,
    is_verified = NULL, language = NULL, last_post_at = NULL, country = NULL,
    is_private = NULL, link_page = NULL, contacts = NULL
  WHERE id = NEW.id;
  DELETE FROM posts WHERE creator_id = NEW.id;
  DELETE FROM snapshots WHERE creator_id = NEW.id;
  DELETE FROM comments_sample WHERE creator_id = NEW.id;
END;
"""

MIGRATIONS = [V1, V2, V3]


def connect(path: Path | str = DB_PATH) -> sqlite3.Connection:
    """Apre il DB, attiva le foreign key, applica le migrazioni mancanti (una transazione l'una)."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    for number, sql in enumerate(MIGRATIONS[version:], start=version + 1):
        try:
            conn.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;")
        except sqlite3.Error:
            conn.rollback()
            raise
    return conn


def advance(conn: sqlite3.Connection, creator_id: int, frm: str, to: str, **fields) -> bool:
    """Porta un creator da `frm` a `to`, aggiornando anche `fields`. Non fa commit.

    Ritorna False se il creator non era in `frm`: rilanciare uno stage non fa nulla.
    Una transizione non prevista solleva sqlite3.IntegrityError (trigger).
    """
    sets = "".join(f", {name} = ?" for name in fields)
    cur = conn.execute(
        f"UPDATE creators SET status = ?, status_changed_at = datetime('now'){sets} "
        "WHERE id = ? AND status = ?",
        (to, *fields.values(), creator_id, frm),
    )
    return cur.rowcount == 1


def add_creator(
    conn: sqlite3.Connection,
    handle: str,
    ig_user_id: str | None = None,
    full_name: str | None = None,
) -> tuple[int, bool]:
    """Inserisce un creator `discovered` se non c'è (per handle o id IG). Ritorna (id, nuovo)."""
    cur = conn.execute(
        "INSERT INTO creators (handle, ig_user_id, full_name) VALUES (?, ?, ?) "
        "ON CONFLICT DO NOTHING",
        (handle.lower(), ig_user_id, full_name),
    )
    if cur.rowcount:
        return cur.lastrowid, True
    row = conn.execute(
        "SELECT id FROM creators WHERE handle = ? OR ig_user_id = ?", (handle, ig_user_id)
    ).fetchone()
    return row[0], False


@dataclass
class Outcome:
    """Esito di uno stage: finisce in una riga di `runs`. In dry-run `plan` dice cosa farebbe."""

    n_in: int = 0
    n_out: int = 0
    apify_cost_usd: float = 0.0
    llm_cost_usd: float = 0.0
    n_excluded: int = 0
    errors: list[str] = field(default_factory=list)
    plan: list[str] = field(default_factory=list)


def start_run(conn: sqlite3.Connection, stage: str) -> int:
    run_id = conn.execute("INSERT INTO runs (stage) VALUES (?)", (stage,)).lastrowid
    conn.commit()
    return run_id


def finish_run(conn: sqlite3.Connection, run_id: int, outcome: Outcome) -> None:
    conn.execute(
        "UPDATE runs SET finished_at = datetime('now'), n_in = ?, n_out = ?, n_excluded = ?, "
        "apify_cost_usd = ?, llm_cost_usd = ?, errors = ? WHERE id = ?",
        (
            outcome.n_in,
            outcome.n_out,
            outcome.n_excluded,
            outcome.apify_cost_usd,
            outcome.llm_cost_usd,
            json.dumps(outcome.errors, ensure_ascii=False) if outcome.errors else None,
            run_id,
        ),
    )
    conn.commit()


def exclude(
    conn: sqlite3.Connection, creator_id: int, frm: str, reason: str, evidence: str, **fields
) -> bool:
    """Porta un creator a `excluded`. Il trigger di V2 cancella i dati personali. Non fa commit."""
    return advance(
        conn,
        creator_id,
        frm,
        "excluded",
        exclude_reason=reason,
        exclude_evidence=evidence,
        **fields,
    )
