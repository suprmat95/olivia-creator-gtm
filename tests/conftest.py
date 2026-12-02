import pytest

from gtm import apify


@pytest.fixture(autouse=True)
def _no_settle_wait(monkeypatch):
    monkeypatch.setattr(apify, "SETTLE_WAIT_SECS", 0)
