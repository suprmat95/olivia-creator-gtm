import json
from pathlib import Path

import pytest
from fake_apify import FakeClient
from typer.testing import CliRunner

from gtm import config, db
from gtm.cli import app
from gtm.enrich import posts, profile

FIXTURES = Path(__file__).parent / "fixtures"
PROFILES = json.loads(
    (FIXTURES / "profile.json").read_text()
)  # creator_01, creator_04, 1 non trovato
POSTS = json.loads((FIXTURES / "posts.json").read_text())  # 3 post di creator_01

ACTORS = config.load().sources.apify.actors
HANDLES = ["creator_01", "creator_04", "creator_18"]


def responder(actor_id, run_input):
    return list(PROFILES if "profile" in actor_id else POSTS)


@pytest.fixture
def conn(tmp_path):
    conn = db.connect(tmp_path / "leads.db")
    for handle in HANDLES:
        db.add_creator(conn, handle)
    yield conn
    conn.close()


def creator(conn, handle):
    return conn.execute("SELECT * FROM creators WHERE handle = ?", (handle,)).fetchone()


def test_profile_fills_creator_columns(conn, tmp_path):
    out = profile.fetch(
        conn,
        ACTORS,
        HANDLES,
        dry_run=False,
        client=FakeClient(responder=responder),
        raw_dir=tmp_path,
    )

    row = creator(conn, "creator_01")
    assert (row["followers"], row["is_business"], row["category"]) == (4967, 0, "Digital creator")
    assert row["last_post_at"] == max(p["timestamp"] for p in PROFILES[0]["latestPosts"])
    assert row["status"] == "discovered"  # M1: l'enrich di prova non fa avanzare lo status
    assert row["business_email"] is None  # l'actor non la restituisce (M1)
    assert out.n_out == 2 and out.errors == ["creator_18: profilo non trovato"]


def test_profile_is_fetched_once(conn, tmp_path):
    profile.fetch(
        conn,
        ACTORS,
        HANDLES,
        dry_run=False,
        client=FakeClient(responder=responder),
        raw_dir=tmp_path,
    )
    client = FakeClient(responder=responder)
    profile.fetch(
        conn, ACTORS, ["creator_01", "creator_04"], dry_run=False, client=client, raw_dir=tmp_path
    )
    assert client.calls == []


def test_posts_are_saved_once_with_limits(conn, tmp_path):
    client = FakeClient(responder=responder)
    out = posts.fetch(conn, ACTORS, HANDLES, 40, dry_run=False, client=client, raw_dir=tmp_path)

    [(_, kwargs)] = client.calls
    assert kwargs["max_items"] == 3 * 40
    assert kwargs["run_input"]["resultsLimit"] == 40
    assert kwargs["run_input"]["dataDetailLevel"] == "detailedData"  # dalla config
    assert out.n_out == 1
    assert conn.execute("SELECT count(*) FROM posts").fetchone()[0] == 3

    again = FakeClient(responder=responder)
    posts.fetch(conn, ACTORS, ["creator_01"], 40, dry_run=False, client=again, raw_dir=tmp_path)
    assert again.calls == []


def test_posts_are_split_into_calls_within_max_items(conn, tmp_path):
    many = [f"creator_x{i}" for i in range(120)]
    for handle in many:
        db.add_creator(conn, handle)
    client = FakeClient()
    posts.fetch(conn, ACTORS, many, 40, dry_run=False, client=client, raw_dir=tmp_path)
    assert [len(kw["run_input"]["username"]) for _, kw in client.calls] == [50, 50, 20]
    assert all(kw["max_items"] <= ACTORS["posts"].max_items for _, kw in client.calls)


def test_post_parse_treats_hidden_counts_as_missing():
    reel = {
        **POSTS[1],
        "likesCount": -1,
        "videoPlayCount": 5400,
        "taggedUsers": [{"username": "creator_02", "id": "1"}],
    }
    row = posts.parse(reel)
    assert (row["likes"], row["views"], row["type"]) == (None, 5400, "clips")
    assert json.loads(row["tagged"]) == ["creator_02"]
    assert posts.parse({"error": "not_found"}) is None


def test_dry_run_estimates_and_writes_nothing(conn, tmp_path):
    client = FakeClient(responder=responder)
    p = profile.fetch(conn, ACTORS, HANDLES, dry_run=True, client=client, raw_dir=tmp_path)
    q = posts.fetch(conn, ACTORS, HANDLES, 40, dry_run=True, client=client, raw_dir=tmp_path)
    assert client.calls == [] and creator(conn, "creator_01")["followers"] is None
    assert p.apify_cost_usd == pytest.approx(3 * 0.0083)
    assert q.apify_cost_usd == pytest.approx(3 * 40 * 0.0023)


def test_cli_enrich_needs_handles_in_m1(no_dotenv):
    result = CliRunner().invoke(app, ["enrich"])
    assert result.exit_code == 1 and "--handles" in result.output


def test_cli_enrich_reports_unknown_handles(tmp_path, monkeypatch, no_dotenv):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "leads.db")
    db.connect(db.DB_PATH).close()
    handles = tmp_path / "handles.txt"
    handles.write_text("# prova\n@Sconosciuto\n")
    result = CliRunner().invoke(app, ["enrich", "--handles", str(handles), "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "sconosciuto: non è tra i creator scoperti" in result.output


def test_collab_post_belongs_to_the_requested_profile(conn, tmp_path):
    collab = {
        **POSTS[2],
        "id": "777",
        "ownerUsername": "brand_partner",
        "inputUrl": "https://www.instagram.com/creator_01",
        "coauthorProducers": [{"username": "creator_01"}],
    }
    posts.fetch(
        conn, ACTORS, ["creator_01"], 40,
        dry_run=False, client=FakeClient([*POSTS, collab]), raw_dir=tmp_path,
    )  # fmt: skip
    owner = conn.execute("SELECT c.handle FROM posts p JOIN creators c ON c.id = p.creator_id "
                         "WHERE p.id = '777'").fetchone()  # fmt: skip
    assert owner[0] == "creator_01"
