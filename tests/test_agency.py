import json
from types import SimpleNamespace

import httpx
import pytest
from fake_apify import FakeClient

from gtm import config, db
from gtm.agency import check, domains

CFG = config.load()

HOMEPAGES = {
    "https://agenziastelle.it": "<html><body><h1>Agenzia Stelle</h1><p>Rappresentiamo in esclusiva "
    "creator e talent del food e del fitness. Scopri il nostro roster e richiedi un booking per i "
    "tuoi progetti con i brand. Talent management dal 2015, con sede a Milano e Roma."
    "</p></body></html>",
    "https://studionutri.it": "<html><body><h1>Studio di nutrizione</h1><p>Visite nutrizionali, "
    "piani alimentari personalizzati e consulenze online. Prenota la tua prima visita con la "
    "dottoressa: ricevo a Bologna il martedì e il giovedì, anche in videochiamata."
    "</p></body></html>",
}


class FakeLLM:
    """Al posto di openai.OpenAI: risponde da `verdicts` (dominio → (agenzia?, citazione))."""

    def __init__(self, verdicts):
        self.verdicts, self.calls = verdicts, []
        self.responses = SimpleNamespace(parse=self.parse)

    def parse(self, **kwargs):
        self.calls.append(kwargs)
        domain = kwargs["input"].split("\n")[0].removeprefix("Dominio: ")
        is_agency, quote = self.verdicts[domain]
        return SimpleNamespace(
            output_parsed=domains.DomainVerdict(is_agency=is_agency, quote=quote),
            status="completed",
            model=kwargs["model"],
            usage=SimpleNamespace(input_tokens=2000, output_tokens=100),
        )


def http_client():
    def handler(request):
        html = HOMEPAGES.get(str(request.url).rstrip("/"))
        return httpx.Response(200, html=html) if html else httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


AGENCY_QUOTE = (True, "Rappresentiamo in esclusiva creator e talent del food e del fitness.")
STUDIO_QUOTE = (False, "Visite nutrizionali, piani alimentari personalizzati e consulenze online.")


@pytest.fixture
def conn(tmp_path):
    conn = db.connect(tmp_path / "leads.db")
    yield conn
    conn.close()


def enriched(conn, handle, bio="", link_page=None, full_name=None, external_url=None):
    cid, _ = db.add_creator(conn, handle, full_name=full_name)
    conn.execute(
        "UPDATE creators SET bio = ?, link_page = ?, external_url = ? WHERE id = ?",
        (bio, json.dumps(link_page) if link_page else None, external_url, cid),
    )
    db.advance(conn, cid, "discovered", "prefiltered")
    db.advance(conn, cid, "prefiltered", "enriched")
    conn.commit()


def run(conn, tmp_path, llm=None, client=None, **kwargs):
    llm = llm or FakeLLM({"agenziastelle.it": AGENCY_QUOTE, "studionutri.it": STUDIO_QUOTE})
    out = check.check(conn, CFG, run_id=None, http=http_client(), llm=llm,
                      client=client or FakeClient([]), raw_dir=tmp_path, **kwargs)  # fmt: skip
    return out, llm


def status(conn, handle):
    r = conn.execute("SELECT * FROM creators WHERE handle = ?", (handle,)).fetchone()
    evidence = json.loads(r["agency_evidence"]) if r["agency_evidence"] else {}
    return r["status"], r["agency_status"], evidence.get("source")


# --- segnali forti → excluded ---


def test_roster(conn, tmp_path):
    enriched(conn, "anna.fit", bio="ricette")
    conn.execute(
        "INSERT INTO agency_roster (handle, agency, source_url) VALUES ('anna.fit', 'Power', 'u')"
    )
    run(conn, tmp_path)
    assert status(conn, "anna.fit") == ("excluded", "represented", "roster")


def test_bio_mention_of_an_agency_account(conn, tmp_path):
    enriched(conn, "bea", bio="Ricette fit 🍳 | @power_agency")
    conn.execute("INSERT INTO accounts (handle, is_agency, evidence, source) "
                 "VALUES ('power_agency', 1, 'account di Power', 'roster')")  # fmt: skip
    run(conn, tmp_path)
    assert status(conn, "bea") == ("excluded", "represented", "bio_mention")


def test_email_on_agency_domain_is_classified_once(conn, tmp_path):
    enriched(conn, "carla", bio="📩 collab: talent@agenziastelle.it")
    enriched(conn, "dora", link_page={"emails": ["dora@agenziastelle.it"], "links": []})

    out, llm = run(conn, tmp_path)

    assert status(conn, "carla") == ("excluded", "represented", "email_domain")
    assert status(conn, "dora") == ("excluded", "represented", "email_domain")
    assert len(llm.calls) == 1  # il secondo creator usa la cache di `domains`
    assert out.llm_cost_usd == pytest.approx((2000 * 0.10 + 100 * 0.50) / 1e6)  # gpt-6-luna
    stored = conn.execute("SELECT is_agency, classified_by FROM domains").fetchone()
    assert tuple(stored) == (1, "llm:gpt-6-luna@domain_v1")
    [call] = llm.calls
    assert call["text_format"] is domains.DomainVerdict and call["reasoning"] == {"effort": "low"}


def test_management_link_to_agency_domain(conn, tmp_path):
    page = {"final_url": "https://linktr.ee/eva", "emails": [], "links": [
        {"url": "https://agenziastelle.it/talent/eva", "text": "Management"},
        {"url": "https://shop.it/ebook", "text": "Il mio ebook"}]}  # fmt: skip
    enriched(conn, "eva", link_page=page)
    run(conn, tmp_path)
    assert status(conn, "eva") == ("excluded", "represented", "link_management")


def test_excluded_row_is_minimized(conn, tmp_path):
    enriched(conn, "carla", bio="collab: talent@agenziastelle.it")
    run(conn, tmp_path)
    r = conn.execute("SELECT bio, exclude_reason, exclude_evidence FROM creators").fetchone()
    assert r["bio"] is None and r["exclude_reason"] == "agency_email_domain"
    assert "talent@agenziastelle.it" in r["exclude_evidence"]


# --- mai escludere senza un segnale forte verificato ---


def test_personal_email_is_independent(conn, tmp_path):
    enriched(conn, "fede", bio="Per collaborazioni scrivi a fede.ricette@gmail.com")
    _, llm = run(conn, tmp_path)
    assert status(conn, "fede") == ("agency_checked", "independent", "personal_email")
    assert llm.calls == []


def test_own_domain_is_independent(conn, tmp_path):
    enriched(conn, "giulia.fit", bio="info@giuliafit.it", full_name="Giulia Rossi")
    _, llm = run(conn, tmp_path)
    assert status(conn, "giulia.fit") == ("agency_checked", "independent", "own_domain")
    assert llm.calls == []


def test_booking_with_own_personal_email_is_not_management(conn, tmp_path):
    enriched(conn, "ilaria", bio="Booking: ilaria.coach@gmail.com")
    run(conn, tmp_path)
    assert status(conn, "ilaria") == ("agency_checked", "independent", "personal_email")


def test_management_contact_not_confirmed_stays_unknown(conn, tmp_path):
    # la nutrizionista che rimanda al suo studio: dominio non di agenzia → non si esclude
    enriched(conn, "dott.nutri", bio="Booking consulenze: info@studionutri.it")
    run(conn, tmp_path)
    assert status(conn, "dott.nutri") == ("agency_checked", "unknown", "bio_management")


def test_many_sponsorships_never_exclude(conn, tmp_path):
    bio = "Ricette fit #adv @nike @yazio @prozis codice LUCA10 per lo sconto"
    enriched(conn, "luca", bio=bio)
    client = FakeClient([
        {"username": "nike", "businessCategoryName": "Sportswear Store", "biography": "Just do it"},
        {"username": "yazio", "businessCategoryName": "App Page", "biography": "Calorie counter"},
        {"username": "prozis", "businessCategoryName": "Brand", "biography": "Nutrition"},
    ])  # fmt: skip
    run(conn, tmp_path, client=client)
    assert status(conn, "luca") == ("agency_checked", "unknown", "none")


def test_invented_quote_is_discarded(conn, tmp_path):
    enriched(conn, "carla", bio="collab: talent@agenziastelle.it")
    llm = FakeLLM({"agenziastelle.it": (True, "Siamo la prima agenzia d'Italia")})  # non nel testo
    out, _ = run(conn, tmp_path, llm=llm)
    assert status(conn, "carla")[0] == "agency_checked"
    assert conn.execute("SELECT count(*) FROM domains").fetchone()[0] == 0
    assert any("citazione non presente" in e for e in out.errors)


def test_unreachable_domain_does_not_exclude_but_is_the_evidence(conn, tmp_path):
    # come francesca.goglino@oneshotagency.it in M2: certificato SSL sbagliato, sito non letto
    enriched(conn, "mara", bio="mara@dominioignoto.it | per collab mara.fit@gmail.com")
    out, llm = run(conn, tmp_path)
    r = conn.execute("SELECT agency_evidence FROM creators WHERE handle = 'mara'").fetchone()
    assert status(conn, "mara") == ("agency_checked", "unknown", "unverified_domain")
    assert "dominioignoto.it non verificato" in json.loads(r[0])["text"]
    assert llm.calls == [] and "non raggiungibile" in out.errors[0]


# --- account menzionati, idempotenza, dry-run ---


def test_mentioned_accounts_are_scraped_once_and_cached(conn, tmp_path):
    enriched(conn, "nina", bio="Mgmt: @stelle.talent")
    client = FakeClient([{"username": "stelle.talent", "businessCategoryName": "Talent Agent"}])
    run(conn, tmp_path, client=client)

    [(_, kwargs)] = client.calls
    assert kwargs["run_input"] == {"usernames": ["stelle.talent"], "includeAboutSection": False}
    assert status(conn, "nina") == ("excluded", "represented", "bio_mention")

    enriched(conn, "olga", bio="Mgmt: @stelle.talent")
    again = FakeClient([])
    run(conn, tmp_path, client=again)
    assert again.calls == [] and status(conn, "olga")[1] == "represented"


def test_second_run_does_nothing(conn, tmp_path):
    enriched(conn, "carla", bio="collab: talent@agenziastelle.it")
    run(conn, tmp_path)
    out, llm = run(conn, tmp_path)
    assert out.n_in == 0 and llm.calls == []


def test_dry_run_calls_nothing_and_writes_nothing(conn, tmp_path):
    enriched(conn, "carla", bio="collab: talent@agenziastelle.it @qualcuno")
    client = FakeClient([])
    out, llm = run(conn, tmp_path, client=client, dry_run=True)
    assert llm.calls == [] and client.calls == []
    assert status(conn, "carla") == ("enriched", None, None)
    assert "domini da classificare con l'LLM: 1" in out.plan
    assert any(line.startswith("account menzionati in bio da controllare: 1") for line in out.plan)


def test_missing_llm_key_leaves_domain_undecided(conn, tmp_path, monkeypatch):
    from openai import OpenAIError

    def no_key():
        raise OpenAIError("The api_key client option must be set")

    monkeypatch.setattr(domains, "default_llm", no_key)
    enriched(conn, "carla", bio="collab: talent@agenziastelle.it")
    out = check.check(conn, CFG, run_id=None, http=http_client(), llm=None,
                      client=FakeClient([]), raw_dir=tmp_path)  # fmt: skip
    assert status(conn, "carla")[0] == "agency_checked"  # nessuna esclusione senza verifica
    assert any("LLM non disponibile" in e for e in out.errors)


# --- email del pulsante contatti e ricontrollo ---


def with_contacts(conn, handle, email, source="contact_button"):
    conn.execute(
        "UPDATE creators SET business_email = ?, contacts = ? WHERE handle = ?",
        (email, json.dumps({"emails": [{"email": email, "source": source}]}), handle),
    )
    conn.commit()


def test_contact_button_personal_email_is_independent(conn, tmp_path):
    enriched(conn, "pia", bio="Ricette fit, scrivimi in DM")
    with_contacts(conn, "pia", "pia.fit@gmail.com")
    run(conn, tmp_path)
    r = conn.execute("SELECT agency_evidence FROM creators WHERE handle = 'pia'").fetchone()
    assert status(conn, "pia") == ("agency_checked", "independent", "personal_email")
    assert "pulsante contatti" in json.loads(r[0])["text"]


def test_contact_button_on_agency_domain_excludes(conn, tmp_path):
    enriched(conn, "rita", bio="Ricette fit")
    with_contacts(conn, "rita", "talent@agenziastelle.it")
    run(conn, tmp_path)
    assert status(conn, "rita") == ("excluded", "represented", "email_domain")


def test_recheck_reassesses_already_checked_creators(conn, tmp_path):
    enriched(conn, "sara", bio="Ricette fit")
    run(conn, tmp_path)
    assert status(conn, "sara") == ("agency_checked", "unknown", "none")

    with_contacts(conn, "sara", "talent@agenziastelle.it")  # arriva l'email del pulsante
    out, _ = run(conn, tmp_path)
    assert out.n_in == 0  # senza --recheck chi è già controllato non si tocca
    run(conn, tmp_path, recheck=True)
    assert status(conn, "sara") == ("excluded", "represented", "email_domain")


def test_recheck_dry_run_writes_nothing(conn, tmp_path):
    enriched(conn, "sara", bio="Ricette fit")
    run(conn, tmp_path)
    with_contacts(conn, "sara", "sara@gmail.com")
    out, _ = run(conn, tmp_path, recheck=True, dry_run=True)
    assert status(conn, "sara") == ("agency_checked", "unknown", "none")
    assert "con i dati in cache: independent (personal_email) 1" in out.plan
