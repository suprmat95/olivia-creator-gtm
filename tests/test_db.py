import sqlite3

import pytest

from gtm import db

TABLES = {
    "status_transitions", "runs", "creators", "source_hits", "source_cursors", "posts",
    "comments_sample", "snapshots", "agency_roster", "domains", "classifications", "scores",
    "outreach", "codes", "conversions",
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
    assert conn.execute("SELECT count(*) FROM status_transitions").fetchone()[0] == 11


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
