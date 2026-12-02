"""Lingua di un testo breve (caption, bio). Se è incerta restituisce None, mai "straniero"."""

import re

from langdetect import DetectorFactory, LangDetectException, detect_langs

DetectorFactory.seed = 0  # langdetect è casuale di default: così è ripetibile

# Link, hashtag, menzioni, emoji e punteggiatura non dicono la lingua.
NOISE = re.compile(r"https?://\S+|[#@][\w.]+|[^\w\s]")


def language(text: str | None, *, min_chars: int, min_prob: float) -> str | None:
    clean = NOISE.sub(" ", text or "")
    if sum(c.isalpha() for c in clean) < min_chars:
        return None
    try:
        best = detect_langs(clean)[0]
    except LangDetectException:
        return None
    return best.lang if best.prob >= min_prob else None
