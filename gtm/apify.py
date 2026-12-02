"""Unico punto di accesso ad Apify (CLAUDE.md, regola 3).

- Si chiamano solo actor presenti in config/sources.yaml, quindi ogni chiamata ha i suoi tre tetti:
  max_items (actor pagati a risultato), max_total_charge_usd (a evento), timeout (a consumo).
- Il chiamante può abbassare max_items (es. --limit), mai alzarlo.
- Il dataset grezzo si salva in data/raw/ prima di restituire gli item, anche per run parziali.
"""

import json
import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from apify_client import ApifyClient

from gtm.config import ROOT, Actor

RAW_DIR = ROOT / "data" / "raw"

# Un run scaduto o interrotto ha già prodotto (e fatto pagare) degli item: si salvano e si usano.
USABLE_STATUSES = {"SUCCEEDED", "TIMED-OUT", "ABORTED"}

# Le charge pay-per-event si contabilizzano qualche secondo dopo la fine del run (verificato in M1).
SETTLE_TRIES = 10
SETTLE_WAIT_SECS = 3.0


@dataclass(frozen=True)
class Result:
    items: list[dict]
    run_id: str | None
    cost_usd: float  # in dry-run è la stima
    raw_path: Path | None
    cost_settled: bool = True  # False: costo letto prima che Apify finisse di contabilizzarlo


def run_actor(
    actors: dict[str, Actor],
    key: str,
    run_input: dict,
    *,
    dry_run: bool,
    max_items: int | None = None,
    client: ApifyClient | None = None,
    raw_dir: Path | None = None,
) -> Result:
    if key not in actors:
        raise KeyError(f"actor '{key}' non presente in config/sources.yaml")
    actor = actors[key]
    limit = actor.max_items if max_items is None else min(max_items, actor.max_items)
    if limit < 1:  # per Apify 0 vuol dire nessun limite
        raise ValueError(f"max_items deve essere almeno 1, non {limit}")

    if dry_run:
        # Prezzo ignoto (prima di M1) → si mostra il tetto di spesa configurato.
        price = actor.price_per_item_usd
        estimate = actor.max_total_charge_usd if price is None else limit * price
        return Result([], None, estimate, None)

    client = client or ApifyClient(_token())
    run_input = {**actor.input, **run_input}
    run = client.actor(actor.id).call(
        run_input=run_input,
        max_items=limit,
        max_total_charge_usd=Decimal(str(actor.max_total_charge_usd)),
        run_timeout=timedelta(seconds=actor.timeout_secs),
        memory_mbytes=actor.memory_mbytes,
    )
    if run is None:
        raise RuntimeError(f"nessun run restituito da {actor.id}")

    items = list(client.dataset(run.default_dataset_id).iterate_items(limit=limit))
    run, settled = _settle(client, run, len(items))
    cost = run.usage_total_usd or 0.0

    path = (raw_dir or RAW_DIR) / datetime.now(UTC).strftime("%Y-%m-%d") / f"{key}_{run.id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    record = {
        "actor": actor.id,
        "input": run_input,
        "limits": {
            "max_items": limit,
            "max_total_charge_usd": actor.max_total_charge_usd,
            "timeout_secs": actor.timeout_secs,
        },
        "cost_usd": cost,
        "cost_settled": settled,
        "run": run.model_dump(mode="json", by_alias=True),
        "items": items,
    }
    tmp.write_text(json.dumps(record, ensure_ascii=False, default=str))
    tmp.replace(path)

    if run.status not in USABLE_STATUSES:
        raise RuntimeError(f"run {run.id} di {actor.id} finito in {run.status}; grezzo in {path}")
    return Result(items, run.id, cost, path, settled)


def _settle(client: ApifyClient, run, n_items: int):
    """Rilegge il run finché Apify ha addebitato e contabilizzato un evento per item.

    Verificato in M1 sulla billing: a fine run le charge arrivano a rate (es. 90 eventi su 100 item)
    e usage_total_usd segue solo quelle contabilizzate. Si addebitano anche gli item di errore
    (profili non trovati, pagine private), quindi l'evento principale arriva a n_items.
    """
    # ponytail: "evento principale = il conteggio più alto", vero per gli actor in config;
    # un actor che addebita meno eventi degli item resta "non definitivo" dopo SETTLE_TRIES
    for _ in range(SETTLE_TRIES):
        charged = run.charged_event_counts or {}
        accounted = run.accounted_charged_event_counts == charged
        if n_items == 0 or (accounted and max(charged.values(), default=0) >= n_items):
            return run, True
        time.sleep(SETTLE_WAIT_SECS)
        run = client.run(run.id).get()
    return run, False


def _token() -> str:
    token = os.environ.get("APIFY_TOKEN")
    if not token:
        raise RuntimeError("APIFY_TOKEN mancante: aggiungilo a .env (vedi .env.example)")
    return token
