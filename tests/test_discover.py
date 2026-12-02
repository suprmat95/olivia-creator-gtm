import json
from pathlib import Path

import pytest
from fake_apify import FakeClient
from typer.testing import CliRunner

from gtm import apify, config, db, sources
from gtm.cli import app
from gtm.config import Competitor

FIXTURES = Path(__file__).parent / "fixtures"
HASHTAG = json.loads((FIXTURES / "hashtag.json").read_text())  # 5 post, 5 autori
TAGGED = json.loads((FIXTURES / "tagged.json").read_text())  # 5 post, 3 autori

# Fonti fisse per i test, indipendenti da config/sources.yaml: 3 hashtag + 2 brand.
_real = config.load()
CFG = _real.model_copy(
    update={
        "sources": _real.sources.model_copy(
            update={
                "hashtags": ["ricettefit", "ricetteproteiche", "colazionefit"],
                "competitors": [
                    Competitor(brand="Yazio", handles=["yazio"]),
                    Competitor(brand="MyFitnessPal", handles=["myfitnesspal"]),
                    Competitor(brand="Fastic", handles=[]),
                ],
            }
        )
    }
)
N_QUERIES = 5


def responder(actor_id, run_input):
    return list(HASHTAG if "hashtag" in actor_id else TAGGED)


@pytest.fixture
def conn(tmp_path):
    conn = db.connect(tmp_path / "leads.db")
    yield conn
    conn.close()


def discover(conn, client, tmp_path, **kwargs):
    return sources.discover(conn, CFG, run_id=None, client=client, raw_dir=tmp_path, **kwargs)


def count(conn, sql):
    return conn.execute(sql).fetchone()[0]


def test_authors_become_discovered_creators_with_hits(conn, tmp_path):
    out = discover(conn, FakeClient(responder=responder), tmp_path)

    assert (out.n_in, out.n_out) == (N_QUERIES, 8)
    assert count(conn, "SELECT count(*) FROM creators WHERE status = 'discovered'") == 8
    hits = dict(conn.execute("SELECT source, count(*) FROM source_hits GROUP BY source").fetchall())
    assert hits == {"hashtag": 3 * 5, "competitor": 2 * 5}
    assert count(conn, "SELECT count(*) FROM source_cursors") == N_QUERIES


def test_competitor_hit_keeps_brand_and_post_date(conn, tmp_path):
    discover(conn, FakeClient(responder=responder), tmp_path)
    row = conn.execute(
        "SELECT query, post_id, post_taken_at FROM source_hits WHERE source = 'competitor' LIMIT 1"
    ).fetchone()
    assert row["query"] in {"yazio", "myfitnesspal"} and row["post_id"] and row["post_taken_at"]


def test_second_run_downloads_and_pays_nothing(conn, tmp_path):
    discover(conn, FakeClient(responder=responder), tmp_path)
    client = FakeClient(responder=responder)
    out = discover(conn, client, tmp_path)
    assert client.calls == [] and out.n_in == 0
    assert count(conn, "SELECT count(*) FROM creators") == 8
    assert count(conn, "SELECT count(*) FROM source_hits") == 25


def test_brand_accounts_are_never_creators(conn, tmp_path):
    own = {**TAGGED[0], "id": "999", "ownerUsername": "yazio"}
    discover(conn, FakeClient(responder=lambda a, i: [own, *TAGGED]), tmp_path)
    assert count(conn, "SELECT count(*) FROM creators WHERE handle = 'yazio'") == 0


def test_limit_caps_new_creators_and_requested_posts(conn, tmp_path):
    client = FakeClient(responder=responder)
    out = discover(conn, client, tmp_path, limit=3)

    assert len(client.calls) == 1
    _, kwargs = client.calls[0]
    assert kwargs["max_items"] == 3 and kwargs["run_input"]["resultsLimit"] == 3
    assert out.n_out == 3 == count(conn, "SELECT count(*) FROM creators")


def test_dry_run_plans_without_calling_or_writing(conn, tmp_path):
    client = FakeClient(responder=responder)
    out = discover(conn, client, tmp_path, dry_run=True)

    assert client.calls == [] and count(conn, "SELECT count(*) FROM creators") == 0
    assert len(out.plan) == N_QUERIES
    assert out.apify_cost_usd == pytest.approx(N_QUERIES * 100 * 0.0023)


def test_failed_query_is_reported_and_retried_next_time(conn, tmp_path):
    out = discover(conn, FakeClient(responder=responder, status="FAILED"), tmp_path)
    assert len(out.errors) == N_QUERIES
    assert count(conn, "SELECT count(*) FROM source_cursors") == 0


def test_cli_writes_a_runs_row(tmp_path, monkeypatch, no_dotenv):
    client = FakeClient(responder=responder, cost=0.01)
    monkeypatch.setattr(config, "load", lambda: CFG)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "leads.db")
    monkeypatch.setattr(apify, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(apify, "ApifyClient", lambda token: client)
    monkeypatch.setenv("APIFY_TOKEN", "test")

    result = CliRunner().invoke(app, ["discover"])

    assert result.exit_code == 0, result.output
    conn = db.connect(tmp_path / "leads.db")
    run = conn.execute("SELECT * FROM runs").fetchone()
    assert (run["stage"], run["n_in"], run["n_out"]) == ("discover", N_QUERIES, 8)
    assert run["apify_cost_usd"] == pytest.approx(N_QUERIES * 0.01)
    assert run["finished_at"] is not None and run["errors"] is None
    assert len(list((tmp_path / "raw").rglob("*.json"))) == N_QUERIES


def test_cli_dry_run_does_not_create_the_db(tmp_path, monkeypatch, no_dotenv):
    monkeypatch.setattr(config, "load", lambda: CFG)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "leads.db")
    result = CliRunner().invoke(app, ["discover", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "stima 1.15 USD" in result.output
    assert not (tmp_path / "leads.db").exists()


def test_authors_with_foreign_captions_are_not_paid_for(conn, tmp_path):
    def post(i, owner, caption):
        return {"id": str(i), "ownerUsername": owner, "caption": caption, "timestamp": "2026-12-01"}

    items = [
        post(1, "es_creator", "Hoy os enseño mi desayuno favorito para el déficit calórico #fit"),
        post(
            2,
            "it_creator",
            "Oggi vi porto la mia colazione proteica preferita, pronta in un attimo",
        ),
        post(3, "solo_emoji", "🍳🥑💪 #ricettefit"),
        post(4, "misto", "My weekly meal prep with chicken, rice and roasted vegetables for lunch"),
        post(5, "misto", "La mia meal prep della settimana con pollo, riso e verdure grigliate"),
    ]
    out = discover(conn, FakeClient(responder=lambda a, i: items), tmp_path)

    handles = {r[0] for r in conn.execute("SELECT handle FROM creators")}
    assert handles == {
        "it_creator",
        "solo_emoji",
        "misto",
    }  # incerta → resta; un post italiano basta
    assert out.n_excluded == 1
