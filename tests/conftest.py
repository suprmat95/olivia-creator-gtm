import pytest

from gtm import apify, config


def _no_real_apify(*args, **kwargs):
    raise AssertionError("i test non chiamano mai Apify: passa un FakeClient")


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    """Regola 4: nessun test parla con servizi esterni, né aspetta il conteggio dei costi."""
    monkeypatch.setattr(apify, "ApifyClient", _no_real_apify)
    monkeypatch.setattr(apify, "SETTLE_WAIT_SECS", 0)
    monkeypatch.delenv("APIFY_TOKEN", raising=False)


@pytest.fixture
def no_dotenv(monkeypatch):
    """Per i test della CLI: il callback non deve caricare il .env vero."""
    monkeypatch.setattr(config, "load_env", lambda: None)
