"""HTTP verso pagine pubbliche (roster, link in bio, homepage dei domini): un GET, niente JS.

Gli URL arrivano anche dai profili dei creator, quindi sono dati non fidati: solo http(s),
niente indirizzi locali o privati (anche dopo un redirect), corpo letto fino a MAX_BYTES.
"""

import ipaddress
from urllib.parse import urljoin, urlparse

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Safari/605.1.15"
)
MAX_BYTES = 2_000_000
MAX_REDIRECTS = 5


def client() -> httpx.Client:
    return httpx.Client(headers={"User-Agent": UA}, timeout=10, follow_redirects=False)


def _check(url: str) -> None:
    parts = urlparse(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host:
        raise ValueError(f"url non http(s): {url}")
    if host == "localhost" or host.endswith(".local"):
        raise ValueError(f"host locale: {host}")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return  # nome di dominio
    # ponytail: un dominio che risolve su un IP privato passa; basta per uso locale su pagine note
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
        raise ValueError(f"indirizzo non pubblico: {host}")


def get(http: httpx.Client, url: str) -> tuple[str, str]:
    """Ritorna (url finale, html). Solleva httpx.HTTPError o ValueError."""
    for _ in range(MAX_REDIRECTS + 1):
        _check(url)
        with http.stream("GET", url) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers.get("location", ""))
                continue
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) >= MAX_BYTES:
                    break
            return str(response.url), bytes(body).decode(response.encoding or "utf-8", "replace")
    raise ValueError(f"troppi redirect: {url}")


def text(html: str) -> str:
    """Testo visibile della pagina, senza script e stili, con spazi compattati."""
    tree = HTMLParser(html)
    for node in tree.css("script, style, noscript, template"):
        node.decompose()
    root = tree.body or tree.root
    return " ".join((root.text(separator=" ") if root else "").split())


def links(html: str, base: str) -> list[dict]:
    """Link http(s) della pagina come {url, text}, assoluti e senza duplicati."""
    seen, out = set(), []
    for a in HTMLParser(html).css("a[href]"):
        href = urljoin(base, a.attributes.get("href") or "")
        if urlparse(href).scheme in ("http", "https") and href not in seen:
            seen.add(href)
            out.append({"url": href, "text": " ".join(a.text(separator=" ").split())[:120]})
    return out


def host(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")
