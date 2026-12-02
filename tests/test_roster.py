import httpx
import pytest

from gtm import db
from gtm.agency import roster
from gtm.config import AgencySite

# Pagine sintetiche con la struttura vista nei siti veri (M2): roster con gli handle in pagina,
# oppure indice con le schede dei singoli talent, e in ogni pagina l'account dell'agenzia.
LIST_PAGE = """<html><body>
<nav><a href="https://www.instagram.com/agenzia_stelle/">IG</a></nav>
<h2>Il roster</h2>
<div><h3>Anna</h3><a href="https://instagram.com/anna.fit">Instagram</a></div>
<div><h3>Bea</h3><a href="https://www.instagram.com/bea_cucina/?hl=it">Instagram</a></div>
<p>Carla <span>@carla.ricette</span></p>
<a href="https://www.instagram.com/p/Cxyz123/">ultimo post</a>
<script>var x = "@non_conta";</script>
</body></html>"""

INDEX = """<html><body>
<a href="/talent/anna/">Anna</a> <a href="/talent/bea/">Bea</a>
<a href="/chi-siamo/">Chi siamo</a> <a href="https://altro.it/talent/zeta/">esterno</a>
<footer><a href="https://instagram.com/power_agency">IG</a></footer>
</body></html>"""

TALENT = """<html><body><h1>{name}</h1>
<p>Ambassador di @brand_partner e amica di @altro.creator</p>
<a href="https://www.instagram.com/{handle}/">Instagram</a>
<footer><a href="https://instagram.com/power_agency">IG</a></footer></body></html>"""

PAGES = {
    "https://stelle.it/talent": LIST_PAGE,
    "https://power.it/": INDEX,
    "https://power.it/talent/anna/": TALENT.format(name="Anna", handle="anna.fit"),
    "https://power.it/talent/bea/": TALENT.format(name="Bea", handle="bea_cucina"),
}


@pytest.fixture
def http():
    requested = []

    def handler(request):
        requested.append(str(request.url))
        html = PAGES.get(str(request.url))
        return httpx.Response(200, html=html) if html else httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    client.requested = requested
    return client


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(roster, "DELAY_SECS", 0)
    conn = db.connect(tmp_path / "leads.db")
    yield conn
    conn.close()


def roster_of(conn, agency):
    return {
        r[0] for r in conn.execute("SELECT handle FROM agency_roster WHERE agency = ?", (agency,))
    }


def test_handles_on_the_roster_page(conn, http):
    site = AgencySite(
        name="Stelle", roster_url="https://stelle.it/talent", own_handles=["agenzia_stelle"]
    )
    out = roster.scrape(conn, site, http, dry_run=False)

    assert roster_of(conn, "Stelle") == {"anna.fit", "bea_cucina", "carla.ricette"}
    assert out.n_out == 3 and out.errors == []
    agency = conn.execute("SELECT is_agency, source FROM accounts WHERE handle = 'agenzia_stelle'")
    assert tuple(agency.fetchone()) == (1, "roster")


def test_handles_on_talent_pages_one_level_down(conn, http):
    site = AgencySite(name="Power", roster_url="https://power.it/",
                      talent_pages=r"/talent/[^/]+/?$", own_handles=["power_agency"])  # fmt: skip
    roster.scrape(conn, site, http, dry_run=False)

    # le @menzioni nel testo delle schede (brand, altri creator) non sono talent
    assert roster_of(conn, "Power") == {"anna.fit", "bea_cucina"}
    assert "https://altro.it/talent/zeta/" not in http.requested  # solo link dello stesso sito
    src = conn.execute("SELECT source_url FROM agency_roster WHERE handle = 'anna.fit'").fetchone()
    assert src[0] == "https://power.it/talent/anna/"


def test_rescrape_updates_without_duplicates(conn, http):
    site = AgencySite(name="Stelle", roster_url="https://stelle.it/talent")
    roster.scrape(conn, site, http, dry_run=False)
    conn.execute("UPDATE agency_roster SET last_seen_at = '2020-01-01 00:00:00'")
    roster.scrape(conn, site, http, dry_run=False)
    rows = conn.execute("SELECT count(*), min(last_seen_at) FROM agency_roster").fetchone()
    assert rows[0] == 4 and rows[1] > "2020-01-01"  # senza own_handles conta anche l'agenzia


def test_hit_respects_max_age(conn):
    conn.execute(
        "INSERT INTO agency_roster (handle, agency, source_url, last_seen_at) VALUES "
        "('vecchio', 'A', 'u', datetime('now', '-200 days')), "
        "('nuovo', 'A', 'u', datetime('now'))"
    )
    assert roster.hit(conn, "nuovo", 120)["agency"] == "A"
    assert roster.hit(conn, "vecchio", 120) is None
    assert roster.hit(conn, "NUOVO", 120) is not None  # handle senza maiuscole


def test_page_without_handles_is_reported(conn, http):
    PAGES["https://vuota.it/"] = "<html><body><div id='app'></div></body></html>"
    out = roster.scrape(
        conn, AgencySite(name="Vuota", roster_url="https://vuota.it/"), http, dry_run=False
    )
    assert out.n_out == 0 and "nessun handle" in out.errors[0]


def test_unreachable_roster_is_an_error_not_a_crash(conn, http):
    out = roster.scrape(
        conn, AgencySite(name="Giù", roster_url="https://giu.it/"), http, dry_run=False
    )
    assert "HTTPStatusError" in out.errors[0]


def test_dry_run_fetches_nothing(conn, http):
    site = AgencySite(name="Stelle", roster_url="https://stelle.it/talent")
    out = roster.scrape(conn, site, http, dry_run=True)
    assert http.requested == [] and roster_of(conn, "Stelle") == set()
    assert out.plan == ["roster Stelle: https://stelle.it/talent"]
