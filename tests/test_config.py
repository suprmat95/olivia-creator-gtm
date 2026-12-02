import copy
import os

import pytest
from pydantic import ValidationError

from gtm import config
from gtm.config import Config


@pytest.fixture
def raw():
    return copy.deepcopy(config.read_raw())


def test_real_config_loads():
    cfg = config.load()
    assert "hashtag" in cfg.sources.apify.actors
    assert sum(cfg.scoring.weights.model_dump().values()) == 100


@pytest.mark.parametrize("field", ["max_items", "max_total_charge_usd", "timeout_secs"])
def test_actor_without_limit_is_rejected(raw, field):
    del raw["sources"]["apify"]["actors"]["hashtag"][field]
    with pytest.raises(ValidationError, match=field):
        Config.model_validate(raw)


@pytest.mark.parametrize("value", [0, -1])
def test_non_positive_limit_is_rejected(raw, value):
    raw["sources"]["apify"]["actors"]["hashtag"]["max_items"] = value
    with pytest.raises(ValidationError):
        Config.model_validate(raw)


def test_unknown_key_is_rejected(raw):
    raw["filters"]["max_follower"] = 1
    with pytest.raises(ValidationError, match="max_follower"):
        Config.model_validate(raw)


def test_weights_must_sum_to_100(raw):
    raw["scoring"]["weights"]["niche_fit"] = 31
    with pytest.raises(ValidationError, match="101"):
        Config.model_validate(raw)


def test_inverted_range_is_rejected(raw):
    raw["filters"]["prefilter_followers"] = {"min": 9000, "max": 5000}
    with pytest.raises(ValidationError, match="min"):
        Config.model_validate(raw)


def test_load_env(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# commento\n\nGTM_A=uno\nexport GTM_B='due'\nGTM_C=\"tre=3\"\nGTM_KEEP=nuovo\n")
    monkeypatch.setattr(os, "environ", {"GTM_KEEP": "vecchio"})

    config.load_env(env)

    assert os.environ == {"GTM_A": "uno", "GTM_B": "due", "GTM_C": "tre=3", "GTM_KEEP": "vecchio"}
