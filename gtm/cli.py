"""CLI: gtm <stage> [--limit N] [--dry-run]. Ogni stage si lancia a mano."""

from typing import Annotated

import typer

from gtm import config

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
    "discover": ("Scopre creator da hashtag e concorrenti.", "M1"),
    "prefilter": ("Follower, lingua, attività, agenzia da bio e roster.", "M2"),
    "enrich": ("Profilo, ultimi post, link in bio.", "M1"),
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


def _pending(name: str, help_text: str, milestone: str) -> None:
    def command(limit: Limit = None, dry_run: DryRun = False) -> None:
        typer.echo(f"{name}: non implementato (arriva in {milestone})", err=True)
        raise typer.Exit(1)

    app.command(name, help=help_text)(command)


for _name, (_help, _milestone) in PENDING.items():
    _pending(_name, _help, _milestone)
