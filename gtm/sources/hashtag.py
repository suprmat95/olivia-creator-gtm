"""Discovery da hashtag italiani di nicchia (spec §3, fonte 2)."""

SOURCE = "hashtag"
ACTOR = "hashtag"


def queries(cfg) -> list[str]:
    return [h.lstrip("#").lower() for h in cfg.sources.hashtags]


def run_input(query: str, n: int) -> dict:
    return {"hashtags": [query], "resultsLimit": n}
