"""Discovery dai post che taggano o menzionano un concorrente (spec §3, fonte 1).

La query è l'handle del brand; brand e data del post finiscono in `source_hits`.
"""

SOURCE = "competitor"
ACTOR = "tagged"


def queries(cfg) -> list[str]:
    return [h.lstrip("@").lower() for c in cfg.sources.competitors for h in c.handles]


def run_input(query: str, n: int) -> dict:
    return {"username": [query], "resultsLimit": n}
