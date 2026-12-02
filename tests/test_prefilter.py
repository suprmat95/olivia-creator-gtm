import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fake_apify import FakeClient

from gtm import config, db, prefilter

FIXTURES = Path(__file__).parent / "fixtures"
PROFILES = json.loads(
    (FIXTURES / "profile.json").read_text()
)  # creator_01 ok, _04 4,1M, _18 assente
CFG = config.load()
NOW = datetime(2026, 12, 2, tzinfo=UTC)
RECENT, OLD = "2026-11-25T10:00:00.000Z", "2026-09-01T10:00:00.000Z"


@pytest.fixture
def conn(tmp_path):
    conn = db.connect(tmp_path / "leads.db")
    yield conn
    conn.close()


def add(conn, handle, with_profile=True, **profile):
    cid, _ = db.add_creator(conn, handle)
    if with_profile:
        cols = {"followers": 20000, "country": "Italy", "language": "it", "last_post_at": RECENT,
                "is_private": 0, "bio": "bio"} | profile  # fmt: skip
        sets = ", ".join(f"{k} = ?" for k in cols)
        conn.execute(f"UPDATE creators SET {sets} WHERE id = ?", (*cols.values(), cid))
    conn.commit()
    return cid


def row(conn, handle):
    return conn.execute("SELECT * FROM creators WHERE handle = ?", (handle,)).fetchone()


def run(conn, tmp_path, client=None, **kwargs):
    return prefilter.prefilter(conn, CFG, run_id=None, client=client or FakeClient([]),
                               raw_dir=tmp_path, now=NOW, **kwargs)  # fmt: skip


@pytest.mark.parametrize(
    ("profile", "reason"),
    [
        ({"is_private": 1}, "private"),
        ({"followers": 3500}, "followers"),
        ({"followers": 250000}, "followers"),
        ({"country": "Spain", "language": "es"}, "not_italian"),
        ({"country": "Spain", "language": None}, "not_italian"),
        ({"country": None, "language": "en"}, "not_italian"),
        ({"last_post_at": OLD}, "inactive"),
        ({"last_post_at": None}, "inactive"),
    ],
)
def test_exclusion_reasons_with_evidence(conn, tmp_path, profile, reason):
    add(conn, "c", **profile)
    out = run(conn, tmp_path)
    r = row(conn, "c")
    assert (r["status"], r["exclude_reason"], out.n_excluded) == ("excluded", reason, 1)
    assert r["exclude_evidence"]
    assert r["bio"] is None  # minimizzazione: il trigger cancella i dati personali


@pytest.mark.parametrize(
    "profile",
    [
        {},  # Italia, italiano
        {"country": "United Kingdom", "language": "it"},  # italiana all'estero
        {"country": None, "language": None},  # tutto incerto: non si esclude
        {"country": "Italy", "language": "en"},  # vive in Italia, scrive in inglese
        {"followers": 4000},
        {"followers": 120000},
    ],
)
def test_passes(conn, tmp_path, profile):
    add(conn, "c", **profile)
    out = run(conn, tmp_path)
    assert row(conn, "c")["status"] == "prefiltered" and out.n_out == 1


def test_roster_excludes_before_paying_the_profile(conn, tmp_path):
    add(conn, "talent.x", with_profile=False)
    conn.execute("INSERT INTO agency_roster (handle, agency, source_url) VALUES "
                 "('talent.x', 'Agenzia', 'https://agenzia.it/talent/x')")  # fmt: skip
    client = FakeClient(PROFILES)

    run(conn, tmp_path, client)

    r = row(conn, "talent.x")
    assert client.calls == []
    assert (r["status"], r["exclude_reason"], r["agency_status"]) == (
        "excluded", "agency_roster", "represented")  # fmt: skip
    assert "Agenzia" in r["exclude_evidence"]


def test_stale_roster_entry_does_not_exclude(conn, tmp_path):
    add(conn, "ex.talent", followers=20000)
    conn.execute("INSERT INTO agency_roster (handle, agency, source_url, last_seen_at) VALUES "
                 "('ex.talent', 'Agenzia', 'u', datetime('now', '-400 days'))")  # fmt: skip
    run(conn, tmp_path)
    assert row(conn, "ex.talent")["status"] == "prefiltered"


def test_missing_profiles_are_fetched_then_filtered(conn, tmp_path):
    for handle in ("creator_01", "creator_04", "creator_18"):
        add(conn, handle, with_profile=False)
    client = FakeClient(PROFILES)

    out = run(conn, tmp_path, client)

    [(_, kwargs)] = client.calls
    assert sorted(kwargs["run_input"]["usernames"]) == ["creator_01", "creator_04", "creator_18"]
    assert kwargs["run_input"]["includeAboutSection"] is True  # dalla config: serve il paese
    assert row(conn, "creator_01")["status"] == "prefiltered"
    assert row(conn, "creator_04")["exclude_reason"] == "followers"  # 4,1 milioni
    assert row(conn, "creator_18")["exclude_reason"] == "not_found"
    assert (out.n_out, out.n_excluded) == (1, 2)


def test_failed_profile_run_leaves_creators_discovered(conn, tmp_path):
    add(conn, "creator_01", with_profile=False)
    run(conn, tmp_path, FakeClient(PROFILES, status="FAILED"))
    assert row(conn, "creator_01")["status"] == "discovered"


def test_second_run_does_nothing(conn, tmp_path):
    add(conn, "creator_01", with_profile=False)
    run(conn, tmp_path, FakeClient(PROFILES))
    client = FakeClient(PROFILES)
    out = run(conn, tmp_path, client)
    assert client.calls == [] and out.n_in == 0


def test_limit_counts_creators(conn, tmp_path):
    for i in range(5):
        add(conn, f"c{i}", followers=20000)
    out = run(conn, tmp_path, limit=2)
    assert out.n_in == 2
    assert (
        conn.execute("SELECT count(*) FROM creators WHERE status = 'prefiltered'").fetchone()[0]
        == 2
    )


def test_dry_run_estimates_and_previews_without_writing(conn, tmp_path):
    add(conn, "senza.profilo", with_profile=False)
    add(conn, "con.profilo", followers=900)
    client = FakeClient(PROFILES)

    out = run(conn, tmp_path, client, dry_run=True)

    assert client.calls == []
    assert out.apify_cost_usd == pytest.approx(0.0083)
    assert "con i dati già presenti: escluso: followers 1" in out.plan
    assert {row(conn, h)["status"] for h in ("senza.profilo", "con.profilo")} == {"discovered"}
