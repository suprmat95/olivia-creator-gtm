import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from gtm import apify
from gtm.config import Actor

ACTORS = {
    "hashtag": Actor(
        id="apify/instagram-hashtag-scraper",
        max_items=100,
        max_total_charge_usd=1.5,
        timeout_secs=600,
    ),
    "priced": Actor(
        id="apify/x",
        max_items=100,
        max_total_charge_usd=9.0,
        timeout_secs=60,
        price_per_item_usd=0.002,
    ),
}


class FakeRun:
    def __init__(self, status):
        self.id, self.status, self.default_dataset_id, self.usage_total_usd = (
            "run1",
            status,
            "ds1",
            0.12,
        )

    def model_dump(self, **_):
        return {"id": self.id, "status": self.status}


class FakeClient:
    """Registra le chiamate al posto di Apify."""

    def __init__(self, items=(), status="SUCCEEDED"):
        self.items, self.status, self.calls = list(items), status, []

    def actor(self, actor_id):
        self._actor_id = actor_id
        return self

    def call(self, **kwargs):
        self.calls.append((self._actor_id, kwargs))
        return FakeRun(self.status)

    def dataset(self, dataset_id):
        return self

    def iterate_items(self, limit):
        return iter(self.items[:limit])


def run(client, tmp_path, **kwargs):
    kwargs.setdefault("dry_run", False)
    return apify.run_actor(
        ACTORS, kwargs.pop("key", "hashtag"), {"hashtags": ["ricettefit"]},
        client=client, raw_dir=tmp_path, **kwargs,
    )  # fmt: skip


def test_every_call_gets_the_three_limits(tmp_path):
    client = FakeClient()
    run(client, tmp_path)
    [(actor_id, kwargs)] = client.calls
    assert actor_id == "apify/instagram-hashtag-scraper"
    assert kwargs["max_items"] == 100
    assert kwargs["max_total_charge_usd"] == Decimal("1.5")
    assert kwargs["run_timeout"] == timedelta(seconds=600)


@pytest.mark.parametrize(("requested", "sent"), [(500, 100), (20, 20)])
def test_caller_can_only_lower_max_items(tmp_path, requested, sent):
    client = FakeClient()
    run(client, tmp_path, max_items=requested)
    assert client.calls[0][1]["max_items"] == sent


@pytest.mark.parametrize("dry_run", [False, True])
def test_zero_max_items_is_refused(tmp_path, dry_run):
    client = FakeClient()
    with pytest.raises(ValueError):
        run(client, tmp_path, max_items=0, dry_run=dry_run)
    assert client.calls == []


def test_raw_dataset_is_saved_before_returning(tmp_path):
    items = [{"id": "p1", "ownerUsername": "marta.fit"}, {"id": "p2", "ownerUsername": "luca"}]
    result = run(FakeClient(items), tmp_path)

    assert result.items == items and result.run_id == "run1" and result.cost_usd == 0.12
    saved = json.loads(Path(result.raw_path).read_text())
    assert saved["items"] == items
    assert saved["input"] == {"hashtags": ["ricettefit"]}
    assert saved["limits"]["max_items"] == 100
    assert result.raw_path.parent.parent == tmp_path
    assert not list(tmp_path.rglob("*.tmp"))


def test_partial_run_is_saved_and_used(tmp_path):
    result = run(FakeClient([{"id": "p1"}], status="TIMED-OUT"), tmp_path)
    assert result.items == [{"id": "p1"}]


def test_failed_run_is_saved_then_raises(tmp_path):
    with pytest.raises(RuntimeError, match="FAILED"):
        run(FakeClient([{"id": "p1"}], status="FAILED"), tmp_path)
    [saved] = tmp_path.rglob("*.json")
    assert json.loads(saved.read_text())["items"] == [{"id": "p1"}]


def test_dry_run_calls_nothing_and_estimates(tmp_path, monkeypatch):
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    client = FakeClient()

    unpriced = run(client, tmp_path, dry_run=True)
    priced = run(client, tmp_path, key="priced", dry_run=True, max_items=50)

    assert client.calls == [] and not list(tmp_path.iterdir())
    assert unpriced.cost_usd == 1.5  # prezzo ignoto → tetto configurato
    assert priced.cost_usd == pytest.approx(0.1)  # 50 × 0.002


def test_unknown_actor_is_refused(tmp_path):
    with pytest.raises(KeyError, match="sources.yaml"):
        run(FakeClient(), tmp_path, key="instagram-anything")


def test_missing_token_names_the_variable(tmp_path, monkeypatch):
    monkeypatch.delenv("APIFY_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="APIFY_TOKEN"):
        apify.run_actor(ACTORS, "hashtag", {}, dry_run=False, raw_dir=tmp_path)


def test_only_the_wrapper_imports_apify_client():
    package = Path(apify.__file__).parent
    offenders = [
        p.name
        for p in package.rglob("*.py")
        if p.name != "apify.py" and "apify_client" in p.read_text()
    ]
    assert offenders == []
