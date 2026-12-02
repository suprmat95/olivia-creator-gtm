"""CLI: gtm <stage> [--limit N] [--dry-run]. Ogni stage si lancia a mano."""

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

from gtm import config, db, sources
from gtm.enrich import posts, profile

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
    "prefilter": ("Follower, lingua, attività, agenzia da bio e roster.", "M2"),
    "agency": ("Controllo agenzia con segnali forti.", "M2"),
    "metrics": ("Metriche e snapshot.", "M3"),
    "classify": ("Classificazione LLM con citazioni verificate.", "M4"),
    "score": ("Score e taglio shortlist/parked.", "M4"),
    "draft": ("Bozze del primo messaggio (mai inviate).", "M5"),
    "sync": ("Sync con lo Sheet, senza toccare le colonne umane.", "M5"),
    "report": ("Report di rendimento per fonte e codici creator.", "M6"),
    "purge": ("Cancella i dati scaduti (esclusi 6 mesi, post 30 giorni).", "M3"),
    "roster": ("Aggiorna i roster delle agenzie.", "M2"),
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


Handles = Annotated[
    Path | None,
    typer.Option(exists=True, dir_okay=False, help="File con un handle per riga (run di prova)."),
]


@app.command(help="Profilo e ultimi post. In M1 solo con --handles, e non cambia lo status.")
def enrich(handles: Handles = None, limit: Limit = None, dry_run: DryRun = False) -> None:
    if handles is None:
        typer.echo(
            "enrich: in M1 gira solo con --handles; la catena prefiltered → enriched arriva in M2",
            err=True,
        )
        raise typer.Exit(1)
    names = [
        line.strip().lstrip("@").lower()
        for line in handles.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    cfg = config.load()
    actors = cfg.sources.apify.actors

    def work(conn: sqlite3.Connection, run_id: int | None) -> db.Outcome:
        def known(h):
            return conn.execute("SELECT 1 FROM creators WHERE handle = ?", (h,)).fetchone()

        def incomplete(h):  # manca il profilo o mancano i post
            return conn.execute(
                "SELECT 1 FROM creators c WHERE handle = ? AND (followers IS NULL OR NOT EXISTS "
                "(SELECT 1 FROM posts p WHERE p.creator_id = c.id))",
                (h,),
            ).fetchone()

        unknown = [h for h in names if not known(h)]
        todo = [h for h in names if h not in unknown and incomplete(h)][:limit]
        p = profile.fetch(conn, actors, todo, dry_run=dry_run)
        q = posts.fetch(conn, actors, todo, cfg.filters.posts_per_creator, dry_run=dry_run)
        return db.Outcome(
            n_in=len(todo),
            n_out=q.n_out,
            apify_cost_usd=p.apify_cost_usd + q.apify_cost_usd,
            errors=[f"{h}: non è tra i creator scoperti" for h in unknown] + p.errors + q.errors,
            plan=p.plan + q.plan,
        )

    _execute("enrich", dry_run, work)


def _pending(name: str, help_text: str, milestone: str) -> None:
    def command(limit: Limit = None, dry_run: DryRun = False) -> None:
        typer.echo(f"{name}: non implementato (arriva in {milestone})", err=True)
        raise typer.Exit(1)

    app.command(name, help=help_text)(command)


for _name, (_help, _milestone) in PENDING.items():
    _pending(_name, _help, _milestone)
