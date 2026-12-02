"""Carica e valida config/*.yaml. Una config non valida non si carica: niente default silenziosi."""

import os
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, PositiveInt, model_validator

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --- sources.yaml ---


class Actor(Strict):
    id: str
    max_items: PositiveInt
    max_total_charge_usd: PositiveFloat
    timeout_secs: PositiveInt
    memory_mbytes: PositiveInt | None = None
    input: dict = {}  # opzioni fisse dell'actor, unite all'input della chiamata
    price_per_item_usd: float | None = Field(default=None, ge=0)


class Apify(Strict):
    actors: dict[str, Actor]


class Competitor(Strict):
    brand: str
    handles: list[str]


class Sources(Strict):
    hashtags: list[str]
    competitors: list[Competitor]
    apify: Apify


# --- filters.yaml ---


class Range(Strict):
    min: PositiveInt
    max: PositiveInt

    @model_validator(mode="after")
    def _ordered(self):
        if self.min > self.max:
            raise ValueError(f"min ({self.min}) > max ({self.max})")
        return self


class Filters(Strict):
    prefilter_followers: Range
    target_followers: Range
    language: str
    max_days_since_last_post: PositiveInt
    posts_per_creator: PositiveInt
    sponsorship_markers: list[str]


# --- agency.yaml ---


class AgencySite(Strict):
    name: str
    roster_url: str


class Agency(Strict):
    management_keywords: list[str]
    personal_email_providers: list[str]
    agencies: list[AgencySite]


# --- scoring.yaml ---


class Weights(Strict):
    niche_fit: int = Field(ge=0)
    reel_views_ratio: int = Field(ge=0)
    median_er: int = Field(ge=0)
    competitor_promo: int = Field(ge=0)
    accepts_collabs: int = Field(ge=0)
    format_fit: int = Field(ge=0)
    comment_quality: int = Field(ge=0)

    @model_validator(mode="after")
    def _sum_100(self):
        total = sum(self.model_dump().values())
        if total != 100:
            raise ValueError(f"i pesi sommano a {total}, devono sommare a 100")
        return self


class Recency(Strict):
    full_after: PositiveInt
    half_before: PositiveInt


class BelowPenalty(Strict):
    below: float
    points: int = Field(le=0)


class AbovePenalty(Strict):
    above: float
    points: int = Field(le=0)


class Penalties(Strict):
    sponsored_vs_organic_er: BelowPenalty
    sponsored_share: AbovePenalty


class Scoring(Strict):
    weights: Weights
    competitor_recency_days: Recency
    penalties: Penalties


# --- llm.yaml ---


class Model(Strict):
    model: str


class Llm(Strict):
    classify: Model
    draft: Model
    domain: Model


# --- tutto ---


class Config(Strict):
    """Un campo per file: l'errore di validazione inizia col nome del file (sources.apify...)."""

    sources: Sources
    filters: Filters
    agency: Agency
    scoring: Scoring
    llm: Llm


def read_raw(config_dir: Path = CONFIG_DIR) -> dict:
    return {
        name: yaml.safe_load((config_dir / f"{name}.yaml").read_text())
        for name in Config.model_fields
    }


def load(config_dir: Path = CONFIG_DIR) -> Config:
    return Config.model_validate(read_raw(config_dir))


def load_env(path: Path = ROOT / ".env") -> None:
    """Legge KEY=VALUE da .env senza sovrascrivere variabili già impostate."""
    # ponytail: niente multilinea, interpolazione o commenti a fine riga; python-dotenv se servono
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip().removeprefix("export ")
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))
