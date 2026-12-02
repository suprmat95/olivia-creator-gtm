import json
from pathlib import Path

import httpx
import pytest
from fake_apify import FakeClient
from typer.testing import CliRunner

from gtm import config, db
from gtm.cli import app
from gtm.enrich import bio_crawler, contacts, enrich, posts, profile

FIXTURES = Path(__file__).parent / "fixtures"
PROFILES = json.loads((FIXTURES / "profile.json").read_text())  # creator_01, _04, 1 non trovato
POSTS = json.loads((FIXTURES / "posts.json").read_text())  # 3 post di creator_01

CFG = config.load()
ACTORS = CFG.sources.apify.actors
HANDLES = ["creator_01", "creator_04", "creator_18"]
GENERIC = CFG.agency.generic_domains


def responder(actor_id, run_input):
    return list(PROFILES if "profile" in actor_id else POSTS)


def http_serving(pages: dict[str, str]) -> httpx.Client:
    """Client HTTP finto: url → html, 404 per il resto."""

    def handler(request):
        html = pages.get(str(request.url))
        return httpx.Response(200, html=html) if html else httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def conn(tmp_path):
    conn = db.connect(tmp_path / "leads.db")
    for handle in HANDLES:
        db.add_creator(conn, handle)
    yield conn
    conn.close()


def creator(conn, handle):
    return conn.execute("SELECT * FROM creators WHERE handle = ?", (handle,)).fetchone()


def fetch_profiles(conn, handles, client, tmp_path, dry_run=False):
    return profile.fetch(
        conn, ACTORS, handles, detect=lambda text: "it", dry_run=dry_run,
        client=client, raw_dir=tmp_path,
    )  # fmt: skip


# --- profilo ---


def test_profile_fills_creator_columns(conn, tmp_path):
    out = fetch_profiles(conn, HANDLES, FakeClient(responder=responder), tmp_path)

    row = creator(conn, "creator_01")
    assert (row["followers"], row["is_business"], row["category"]) == (4967, 0, "Digital creator")
    assert row["last_post_at"] == max(p["timestamp"] for p in PROFILES[0]["latestPosts"])
    assert (row["country"], row["language"], row["is_private"]) == ("Italy", "it", 0)
    assert creator(conn, "creator_04")["country"] is None  # "Not shared" = non dichiarato
    assert row["business_email"] is None  # l'actor non la restituisce (M1)
    assert out.n_out == 2 and out.errors == ["creator_18: profilo non trovato"]


def test_empty_external_url_means_no_link():
    item = {**PROFILES[0], "externalUrl": ""}
    assert profile.parse(item)["external_url"] is None


def test_profile_is_fetched_once(conn, tmp_path):
    fetch_profiles(conn, HANDLES, FakeClient(responder=responder), tmp_path)
    client = FakeClient(responder=responder)
    fetch_profiles(conn, ["creator_01", "creator_04"], client, tmp_path)
    assert client.calls == []


# --- post ---


def test_posts_are_saved_once_with_limits(conn, tmp_path):
    client = FakeClient(responder=responder)
    out = posts.fetch(conn, ACTORS, HANDLES, 24, dry_run=False, client=client, raw_dir=tmp_path)

    [(_, kwargs)] = client.calls
    assert kwargs["max_items"] == 3 * 24
    assert kwargs["run_input"]["resultsLimit"] == 24
    assert kwargs["run_input"]["dataDetailLevel"] == "detailedData"  # dalla config
    assert out.n_out == 1
    assert conn.execute("SELECT count(*) FROM posts").fetchone()[0] == 3

    again = FakeClient(responder=responder)
    posts.fetch(conn, ACTORS, ["creator_01"], 24, dry_run=False, client=again, raw_dir=tmp_path)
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
    owner = conn.execute(
        "SELECT c.handle FROM posts p JOIN creators c ON c.id = p.creator_id WHERE p.id = '777'"
    ).fetchone()
    assert owner[0] == "creator_01"


# --- link in bio ---

LINKTREE = (FIXTURES / "linkinbio.html").read_text()


def test_crawl_extracts_visible_emails_and_links():
    page = bio_crawler.crawl(http_serving({"https://linktr.ee/creator_01": LINKTREE}),
                             "https://linktr.ee/creator_01", GENERIC)  # fmt: skip
    assert page["emails"] == ["collab@agenziastelle.it", "creator01@gmail.com"]
    texts = {link["text"]: link["url"] for link in page["links"]}
    assert texts["Management"] == "https://agenziastelle.it/talent/creator01"
    assert "error" not in page


@pytest.mark.parametrize(
    "url", ["javascript:alert(1)", "http://localhost/admin", "http://192.168.1.1/", "ftp://x.it/"]
)
def test_crawl_refuses_non_public_urls(url):
    page = bio_crawler.crawl(http_serving({}), url, GENERIC)
    assert "ValueError" in page["error"]


def test_crawl_records_http_errors():
    page = bio_crawler.crawl(http_serving({}), "https://example.com/missing", GENERIC)
    assert "HTTPStatusError" in page["error"]


# --- stage ---


def prefiltered(conn, handle, external_url=None):
    cid = creator(conn, handle)["id"]
    conn.execute("UPDATE creators SET external_url = ? WHERE id = ?", (external_url, cid))
    db.advance(conn, cid, "discovered", "prefiltered")
    conn.commit()


def test_stage_enriches_prefiltered_with_posts_and_link_page(conn, tmp_path):
    prefiltered(conn, "creator_01", "https://linktr.ee/creator_01")
    http = http_serving({"https://linktr.ee/creator_01": LINKTREE})

    out = enrich(conn, CFG, run_id=None, http=http, client=FakeClient(responder=responder),
                 raw_dir=tmp_path)  # fmt: skip

    row = creator(conn, "creator_01")
    assert row["status"] == "enriched" and out.n_out == 1
    assert json.loads(row["link_page"])["emails"] == [
        "collab@agenziastelle.it",
        "creator01@gmail.com",
    ]
    assert creator(conn, "creator_04")["status"] == "discovered"  # non era prefiltered


def test_stage_without_posts_stays_prefiltered(conn, tmp_path):
    prefiltered(conn, "creator_04")
    enrich(conn, CFG, run_id=None, http=http_serving({}), client=FakeClient([]), raw_dir=tmp_path)
    assert creator(conn, "creator_04")["status"] == "prefiltered"


def test_manual_handles_fetch_but_do_not_change_status(conn, tmp_path):
    out = enrich(conn, CFG, run_id=None, handles=["creator_01", "ignoto"], http=http_serving({}),
                 client=FakeClient(responder=responder), raw_dir=tmp_path)  # fmt: skip
    row = creator(conn, "creator_01")
    assert row["status"] == "discovered" and row["followers"] == 4967
    assert "ignoto: non è tra i creator scoperti" in out.errors


def test_stage_dry_run_estimates_and_writes_nothing(conn, tmp_path):
    prefiltered(conn, "creator_01", "https://linktr.ee/creator_01")
    client = FakeClient(responder=responder)
    out = enrich(conn, CFG, run_id=None, dry_run=True, http=http_serving({}), client=client,
                 raw_dir=tmp_path)  # fmt: skip
    assert client.calls == [] and creator(conn, "creator_01")["link_page"] is None
    assert out.apify_cost_usd == pytest.approx(24 * 0.0023 + 0.007)  # post + contatti
    assert "link in bio da leggere: 1 (gratis)" in out.plan


def test_cli_enrich_dry_run(tmp_path, monkeypatch, no_dotenv):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "leads.db")
    db.connect(db.DB_PATH).close()
    handles = tmp_path / "handles.txt"
    handles.write_text("# prova\n@Sconosciuto\n")
    result = CliRunner().invoke(app, ["enrich", "--handles", str(handles), "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "sconosciuto: non è tra i creator scoperti" in result.output
    assert CliRunner().invoke(app, ["enrich", "--dry-run"]).exit_code == 0


# --- link in bio bloccati (403) → actor ---

LINKTREE_ITEMS = json.loads((FIXTURES / "linktree.json").read_text())  # dal dump reale di M2


def http_blocking():
    """Come Linktree in M2: 403 a qualunque richiesta."""
    return httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(403)))


def test_blocked_link_page_is_read_through_the_actor(conn, tmp_path):
    url = "https://linktr.ee/Creator_01/?utm_source=ig"  # maiuscole e query come nei profili veri
    prefiltered(conn, "creator_01", url)
    client = FakeClient(responder=lambda actor, run_input: (
        LINKTREE_ITEMS if "biolink" in actor else POSTS))  # fmt: skip

    enrich(conn, CFG, run_id=None, http=http_blocking(), client=client, raw_dir=tmp_path)

    linktree_calls = [kw for actor, kw in client.calls if "biolink" in actor]
    assert [kw["run_input"]["profileUrls"] for kw in linktree_calls] == [[url]]
    page = json.loads(creator(conn, "creator_01")["link_page"])
    assert page["via"] == "actor" and "error" not in page
    assert page["emails"] == ["collab.creator01@gmail.com"]  # help@linktr.ee è un dominio generico
    assert {"url": "https://eu.womensbest.com/link2", "text": "Women's Best | -10% CODICE"} in page[
        "links"
    ]
    assert creator(conn, "creator_01")["status"] == "enriched"


def test_actor_is_not_called_when_nothing_is_blocked(conn, tmp_path):
    prefiltered(conn, "creator_01", "https://linktr.ee/creator_01")
    client = FakeClient(responder=responder)
    enrich(conn, CFG, run_id=None, http=http_serving({"https://linktr.ee/creator_01": LINKTREE}),
           client=client, raw_dir=tmp_path)  # fmt: skip
    assert not [actor for actor, _ in client.calls if "biolink" in actor]


def test_failed_actor_keeps_the_403_and_reports_it(conn, tmp_path):
    prefiltered(conn, "creator_01", "https://linktr.ee/creator_01")
    client = FakeClient(responder=lambda actor, run_input: [] if "biolink" in actor else POSTS)
    out = enrich(conn, CFG, run_id=None, http=http_blocking(), client=client, raw_dir=tmp_path)
    page = json.loads(creator(conn, "creator_01")["link_page"])
    assert "403" in page["error"]
    assert "link in bio non letto dall'actor: https://linktr.ee/creator_01" in out.errors


# --- email del pulsante contatti (actor `contacts`) ---

CONTACT_ITEMS = json.loads((FIXTURES / "contacts.json").read_text())  # dal dump reale di M2


def test_contacts_parse_marks_the_contact_button():
    button, found = contacts.parse(CONTACT_ITEMS[0])
    assert button == "creator01.collab@gmail.com"
    assert found == {
        "emails": [{"email": "creator01.collab@gmail.com", "source": "contact_button"}]
    }
    assert contacts.parse({"username": "x", "igPublicEmail": "A@B.it", "emails": [],
                           "emailSources": []}) == ("a@b.it", {"emails": [  # fmt: skip
        {"email": "a@b.it", "source": "contact_button"}]})  # fmt: skip


def test_stage_saves_contacts_once(conn, tmp_path):
    for handle in ("creator_01", "creator_04"):
        prefiltered(conn, handle)

    def contacts_actor(actor, run_input):  # come l'actor vero: solo i profili richiesti
        if "email-phone" not in actor:
            return POSTS
        return [i for i in CONTACT_ITEMS if i["username"] in run_input["usernames"]]

    client = FakeClient(responder=contacts_actor)
    enrich(conn, CFG, run_id=None, http=http_serving({}), client=client, raw_dir=tmp_path)

    calls = [kw for actor, kw in client.calls if "email-phone" in actor]
    assert [sorted(kw["run_input"]["usernames"]) for kw in calls] == [["creator_01", "creator_04"]]
    assert calls[0]["run_input"]["includeThirdPartyContacts"] is False  # niente email dei brand
    assert creator(conn, "creator_01")["business_email"] == "creator01.collab@gmail.com"
    assert json.loads(creator(conn, "creator_04")["contacts"]) == {"emails": []}

    again = FakeClient(responder=lambda actor, run_input: CONTACT_ITEMS)
    enrich(conn, CFG, run_id=None, handles=["creator_01"], http=http_serving({}), client=again,
           raw_dir=tmp_path)  # fmt: skip
    assert not [a for a, _ in again.calls if "email-phone" in a]
