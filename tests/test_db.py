import sqlite3

import pytest

from gtm import db

TABLES = {
    "status_transitions", "runs", "creators", "source_hits", "source_cursors", "posts",
    "comments_sample", "snapshots", "agency_roster", "domains", "classifications", "scores",
    "outreach", "codes", "conversions", "accounts",
}  # fmt: skip


@pytest.fixture
def conn(tmp_path):
    conn = db.connect(tmp_path / "leads.db")
    yield conn
    conn.close()


def new_creator(conn, handle="marta.fit"):
    return conn.execute("INSERT INTO creators (handle) VALUES (?)", (handle,)).lastrowid


def status(conn, creator_id):
    return conn.execute("SELECT status FROM creators WHERE id = ?", (creator_id,)).fetchone()[0]


def test_creates_all_tables(conn):
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    assert {r[0] for r in rows} == TABLES


def test_connect_twice_is_a_no_op(tmp_path):
    db.connect(tmp_path / "leads.db").close()
    conn = db.connect(tmp_path / "leads.db")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
    assert conn.execute("SELECT count(*) FROM status_transitions").fetchone()[0] == 12


def test_allowed_transition(conn):
    cid = new_creator(conn)
    assert db.advance(conn, cid, "discovered", "prefiltered")
    assert status(conn, cid) == "prefiltered"


def test_transition_outside_the_machine_is_rejected(conn):
    cid = new_creator(conn)
    with pytest.raises(sqlite3.IntegrityError, match="invalid status transition"):
        db.advance(conn, cid, "discovered", "scored")
    assert status(conn, cid) == "discovered"


def test_advance_from_wrong_status_does_nothing(conn):
    cid = new_creator(conn)
    db.advance(conn, cid, "discovered", "prefiltered")
    assert not db.advance(conn, cid, "discovered", "prefiltered")
    assert status(conn, cid) == "prefiltered"


def test_excluded_requires_reason_and_evidence(conn):
    cid = new_creator(conn)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.advance(conn, cid, "discovered", "excluded", exclude_reason="roster")
    assert db.advance(
        conn, cid, "discovered", "excluded", exclude_reason="roster", exclude_evidence="Agenzia X"
    )


def test_represented_requires_evidence(conn):
    cid = new_creator(conn)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        conn.execute("UPDATE creators SET agency_status = 'represented' WHERE id = ?", (cid,))
    conn.execute("UPDATE creators SET agency_status = 'unknown' WHERE id = ?", (cid,))


def test_handle_is_case_insensitive(conn):
    new_creator(conn, "Marta.Fit")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        new_creator(conn, "marta.fit")


def test_foreign_keys_are_on(conn):
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute(
            "INSERT INTO source_hits (creator_id, source, query) VALUES (999, 'hashtag', 'x')"
        )


def test_creator_with_code_cannot_be_deleted(conn):
    cid = new_creator(conn)
    conn.execute("INSERT INTO codes VALUES ('MARTA10', ?, datetime('now'))", (cid,))
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute("DELETE FROM creators WHERE id = ?", (cid,))


def test_excluded_keeps_only_handle_reason_and_dates(conn):
    cid = new_creator(conn)
    conn.execute(
        "UPDATE creators SET ig_user_id = '42', bio = 'bio', followers = 9000, country = 'Italy', "
        "link_page = '{}', contacts = '{}', business_email = 'a@b.it' WHERE id = ?",
        (cid,),
    )
    conn.execute(
        "INSERT INTO posts (id, creator_id, taken_at) VALUES ('p1', ?, '2026-12-01')", (cid,)
    )

    assert db.exclude(conn, cid, "discovered", "followers", "900 follower")

    row = conn.execute("SELECT * FROM creators WHERE id = ?", (cid,)).fetchone()
    assert (row["handle"], row["ig_user_id"], row["exclude_reason"]) == (
        "marta.fit",
        "42",
        "followers",
    )
    assert row["bio"] is None and row["followers"] is None and row["country"] is None
    assert row["link_page"] is None and row["contacts"] is None and row["business_email"] is None
    assert conn.execute("SELECT count(*) FROM posts").fetchone()[0] == 0


def test_v1_database_with_data_migrates(tmp_path):
    path = tmp_path / "leads.db"
    old = sqlite3.connect(path)
    old.executescript(f"BEGIN;{db.V1}\nPRAGMA user_version = 1;COMMIT;")
    old.execute("INSERT INTO creators (handle, followers) VALUES ('vecchio', 5000)")
    old.commit()
    old.close()

    conn = db.connect(path)
    row = conn.execute("SELECT handle, followers, country FROM creators").fetchone()
    assert tuple(row) == ("vecchio", 5000, None)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)


def test_agency_recheck_goes_back_to_enriched(conn):
    cid = new_creator(conn)
    for frm, to in [("discovered", "prefiltered"), ("prefiltered", "enriched"),
                    ("enriched", "agency_checked"), ("agency_checked", "enriched")]:  # fmt: skip
        assert db.advance(conn, cid, frm, to)
