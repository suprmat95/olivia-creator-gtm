"""CLI: gtm <stage> [--limit N] [--dry-run]. Ogni stage si lancia a mano."""

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

from gtm import config, db, prefilter, sources, web
from gtm.agency import check, roster
from gtm.enrich import enrich as enrich_stage

app = typer.Typer(no_args_is_help=True, help="Pipeline creator Instagram per Olivia.")

Limit = Annotated[int | None, typer.Option(min=1, help="Massimo di creator nuovi da processare.")]
DryRun = Annotated[
    bool,
    typer.Option(
        "--dry-run",
        help="Non scrive su DB/Sheet e non chiama servizi a pagamento: stampa la stima.",
    ),
]

# Stage non ancora implementati → milestone che li implementa. Ogni milestone toglie
# la sua riga e scrive il comando vero.
PENDING = {
    "metrics": ("Metriche e snapshot.", "M3"),
    "classify": ("Classificazione LLM con citazioni verificate.", "M4"),
    "score": ("Score e taglio shortlist/parked.", "M4"),
    "draft": ("Bozze del primo messaggio (mai inviate).", "M5"),
    "sync": ("Sync con lo Sheet, senza toccare le colonne umane.", "M5"),
    "report": ("Report di rendimento per fonte e codici creator.", "M6"),
    "purge": ("Cancella i dati scaduti (esclusi 6 mesi, post 30 giorni).", "M3"),
}


@app.callback()
def main() -> None:
    config.load_env()


def _open(dry_run: bool) -> sqlite3.Connection:
    """In dry-run il DB non si crea: se manca, si lavora su uno vuoto in memoria."""
    return db.connect(":memory:" if dry_run and not db.DB_PATH.exists() else db.DB_PATH)


def _execute(
    stage: str, dry_run: bool, work: Callable[[sqlite3.Connection, int | None], db.Outcome]
) -> None:
    """Esegue lo stage, scrive la sua riga in `runs` (non in dry-run) e stampa l'esito."""
    conn = _open(dry_run)
    run_id = None if dry_run else db.start_run(conn, stage)
    out = db.Outcome()
    try:
        out = work(conn, run_id)
    except Exception as e:
        out.errors.append(f"{type(e).__name__}: {e}")
        raise
    finally:
        if run_id is not None:
            db.finish_run(conn, run_id, out)
        conn.close()
    for line in out.plan:
        typer.echo(f"  {line}")
    cost = f"stima {out.apify_cost_usd:.2f}" if dry_run else f"costo Apify {out.apify_cost_usd:.4f}"
    typer.echo(f"{stage}: in {out.n_in}, out {out.n_out}, {cost} USD")
    for error in out.errors:
        typer.echo(f"  ! {error}", err=True)


@app.command(help="Scopre creator da hashtag e concorrenti. Una query già scaricata non si ripaga.")
def discover(limit: Limit = None, dry_run: DryRun = False) -> None:
    cfg = config.load()
    _execute(
        "discover",
        dry_run,
        lambda conn, run_id: sources.discover(
            conn, cfg, run_id=run_id, limit=limit, dry_run=dry_run
        ),
    )


@app.command("roster", help="Roster delle agenzie (config/agency.yaml) → agency_roster. Gratis.")
def roster_cmd(limit: Limit = None, dry_run: DryRun = False) -> None:
    cfg = config.load()

    def work(conn: sqlite3.Connection, run_id: int | None) -> db.Outcome:
        out = db.Outcome()
        with web.client() as http:
            for site in cfg.agency.agencies[:limit]:
                r = roster.scrape(conn, site, http, dry_run=dry_run)
                out.n_in, out.n_out = out.n_in + r.n_in, out.n_out + r.n_out
                out.errors += r.errors
                out.plan += r.plan or [f"{site.name}: {r.n_out} handle"]
        return out

    _execute("roster", dry_run, work)


@app.command(
    "prefilter", help="Roster gratis, poi profilo con paese e filtri: follower, Italia, attività."
)
def prefilter_cmd(limit: Limit = None, dry_run: DryRun = False) -> None:
    cfg = config.load()
    _execute(
        "prefilter",
        dry_run,
        lambda conn, run_id: prefilter.prefilter(
            conn, cfg, run_id=run_id, limit=limit, dry_run=dry_run
        ),
    )


Handles = Annotated[
    Path | None,
    typer.Option(exists=True, dir_okay=False, help="Controllo a mano: un handle per riga."),
]


@app.command(help="Ultimi post e link in bio dei prefiltrati. Con --handles: controllo a mano.")
def enrich(handles: Handles = None, limit: Limit = None, dry_run: DryRun = False) -> None:
    names = None
    if handles is not None:
        names = [
            line.strip().lstrip("@").lower()
            for line in handles.read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
    cfg = config.load()

    def work(conn: sqlite3.Connection, run_id: int | None) -> db.Outcome:
        with web.client() as http:
            return enrich_stage(
                conn, cfg, run_id=run_id, limit=limit, dry_run=dry_run, handles=names, http=http
            )

    _execute("enrich", dry_run, work)


Recheck = Annotated[
    bool,
    typer.Option("--recheck", help="Ricontrolla anche chi è già passato (es. dopo email nuove)."),
]


@app.command(help="Filtro agenzia: esclude solo con un segnale forte verificato.")
def agency(limit: Limit = None, dry_run: DryRun = False, recheck: Recheck = False) -> None:
    cfg = config.load()

    def work(conn: sqlite3.Connection, run_id: int | None) -> db.Outcome:
        with web.client() as http:
            return check.check(
                conn, cfg, run_id=run_id, limit=limit, dry_run=dry_run, http=http, recheck=recheck
            )

    _execute("agency", dry_run, work)


def _pending(name: str, help_text: str, milestone: str) -> None:
    def command(limit: Limit = None, dry_run: DryRun = False) -> None:
        typer.echo(f"{name}: non implementato (arriva in {milestone})", err=True)
        raise typer.Exit(1)

    app.command(name, help=help_text)(command)


for _name, (_help, _milestone) in PENDING.items():
    _pending(_name, _help, _milestone)
