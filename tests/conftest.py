import httpx
import pytest

from gtm import apify, config, web
from gtm.agency import domains


def _forbidden(*args, **kwargs):
    raise AssertionError("i test non chiamano mai servizi esterni: usa un client finto")


def _offline_http():
    return httpx.Client(transport=httpx.MockTransport(_forbidden))


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    """Regola 4: nessun test parla con Apify, LLM o siti web, né aspetta il conteggio dei costi."""
    monkeypatch.setattr(apify, "ApifyClient", _forbidden)
    monkeypatch.setattr(apify, "SETTLE_WAIT_SECS", 0)
    monkeypatch.setattr(domains, "default_llm", _forbidden)
    monkeypatch.setattr(web, "client", _offline_http)
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


@pytest.fixture
def no_dotenv(monkeypatch):
    """Per i test della CLI: il callback non deve caricare il .env vero."""
    monkeypatch.setattr(config, "load_env", lambda: None)
