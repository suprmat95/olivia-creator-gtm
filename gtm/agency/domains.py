"""Dominio di un'email o di un link → agenzia di talent sì/no (spec §5).

Dominio nuovo: crawl della homepage, poi LLM con risposta strutturata e citazione. La citazione
deve comparire nel testo (CLAUDE.md, regola 6): se non c'è, la risposta si scarta, non si salva in
cache e nessuno viene escluso. Una risposta valida resta in `domains` per sempre.
"""

import sqlite3
import unicodedata

import httpx
from openai import OpenAI, OpenAIError
from pydantic import BaseModel

from gtm import web
from gtm.config import Config

MAX_CHARS = 15_000  # testo della homepage passato al modello
MIN_CHARS = 200  # sotto, la homepage non dice nulla


class DomainVerdict(BaseModel):
    is_agency: bool
    quote: str


def default_llm():
    return OpenAI()  # legge OPENAI_API_KEY; senza chiave solleva OpenAIError


def normalize(text: str) -> str:
    """Minuscolo, senza accenti, spazi compattati: per confrontare citazione e testo."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " ".join(plain.lower().split())


def cached(conn: sqlite3.Connection, domain: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT is_agency, evidence FROM domains WHERE domain = ?", (domain,)
    ).fetchone()


def classify(
    conn: sqlite3.Connection, domain: str, *, cfg: Config, http: httpx.Client, llm
) -> tuple[bool | None, float, str | None]:
    """Ritorna (agenzia?, costo LLM in USD, errore). None = non deciso: non esclude nessuno."""
    try:
        _, html = web.get(http, f"https://{domain}")
    except (httpx.HTTPError, ValueError) as e:
        return None, 0.0, f"{domain}: homepage non raggiungibile ({type(e).__name__})"
    text = web.text(html)[:MAX_CHARS]
    if len(text) < MIN_CHARS:
        return None, 0.0, f"{domain}: homepage senza testo leggibile"

    task = cfg.llm.domain
    try:
        response = llm.responses.parse(
            model=task.model,
            instructions=task.prompt_text(),
            input=f"Dominio: {domain}\n\nTesto della homepage:\n{text}",
            text_format=DomainVerdict,
            max_output_tokens=task.max_tokens,
            **({"reasoning": {"effort": task.effort}} if task.effort else {}),
        )
    except OpenAIError as e:  # rete, quota, chiave: il dominio resta da decidere
        return None, 0.0, f"{domain}: errore LLM ({type(e).__name__})"
    price = cfg.llm.prices_usd_per_mtok[task.model]
    usage = response.usage
    cost = (usage.input_tokens * price.input + usage.output_tokens * price.output) / 1_000_000

    verdict = response.output_parsed
    if verdict is None:  # rifiuto o risposta troncata
        return None, cost, f"{domain}: nessuna risposta valida ({response.status})"
    if not verdict.quote.strip() or normalize(verdict.quote) not in normalize(text):
        return None, cost, f"{domain}: citazione non presente nel testo, risposta scartata"
    conn.execute(
        "INSERT OR REPLACE INTO domains (domain, is_agency, evidence, classified_by) "
        "VALUES (?, ?, ?, ?)",
        (domain, verdict.is_agency, verdict.quote[:500], f"llm:{task.model}@{task.prompt}"),
    )
    conn.commit()
    return verdict.is_agency, cost, None
