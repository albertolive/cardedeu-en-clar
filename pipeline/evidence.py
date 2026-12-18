"""Read-only official-source research and local editorial review, separate from publication."""

from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import time
import unicodedata
from collections import Counter, deque
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from html import escape
from pathlib import Path
from urllib.parse import parse_qs, urldefrag, urlencode, urljoin, urlsplit
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup
from defusedxml.ElementTree import ParseError
from pydantic import BaseModel, ConfigDict, Field

from .collect import (
    MAX_BYTES,
    Web,
    article_html,
    clean,
    feed,
    parse_bopb_search,
    parse_etauler_rss,
)
from .store import D1, VAR, config
from .taxonomy import is_public

HOSTS = frozenset(
    {
        "www.cardedeu.cat",
        "cardedeu.cat",
        "bop.diba.cat",
        "tauler.seu-e.cat",
        "dogc.gencat.cat",
        "portaljuridic.gencat.cat",
        "dtes.gencat.cat",
        "www.boe.es",
        "boe.es",
        "www.transportes.gob.es",
        "preinscripcio.gencat.cat",
    }
)
MONTHS = [
    "gener",
    "febrer",
    "març",
    "abril",
    "maig",
    "juny",
    "juliol",
    "agost",
    "setembre",
    "octubre",
    "novembre",
    "desembre",
]


@dataclass(frozen=True)
class Passage:
    url: str
    title: str
    captured_at: str
    sha256: str
    text: str
    page: int | None = None
    published: str | None = None
    method: str = "html"

    @property
    def id(self):
        fingerprint = f"{self.url}\n{self.sha256}\n{self.page}\n{self.text}"
        return hashlib.sha256(fingerprint.encode()).hexdigest()[:20]

    @property
    def citation(self):
        return f"{self.url}#page={self.page}" if self.page else self.url


class CitedText(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    text: str = Field(min_length=8, max_length=460)
    evidence_id: str = Field(min_length=20, max_length=20)
    quote: str = Field(min_length=16, max_length=900)


class SuggestedClaims(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claims: list[CitedText] = Field(max_length=12)


def official_url(raw, base="https://www.cardedeu.cat/"):
    url = urldefrag(urljoin(base, raw.strip())).url
    p = urlsplit(url)
    if p.scheme != "https" or p.netloc not in HOSTS or "\\" in url:
        raise ValueError("URL fora de les fonts oficials admeses")
    return url


class OfficialWeb(Web):
    """Keep the original and final allowlisted URL for independent egress checks."""

    def __init__(self):
        super().__init__()
        self.effective_urls = {}

    def __call__(self, value):
        url = official_url(value)
        for _ in range(5):
            time.sleep(0.25)
            with self.client.stream("GET", url) as response:
                if response.is_redirect:
                    url = official_url(response.headers["location"], url)
                    continue
                response.raise_for_status()
                result = bytearray()
                for chunk in response.iter_bytes(65536):
                    result.extend(chunk)
                    if len(result) > MAX_BYTES:
                        raise ValueError("Document de més de 25 MiB")
                self.effective_urls[value] = url
                return bytes(result)
        raise ValueError("Massa redireccions")


def search_url(query):
    return "https://www.cardedeu.cat/search?" + urlencode({"search": query})


def search_results(raw, url):
    soup = BeautifulSoup(raw, "html.parser")
    chosen = {}
    for a in soup.select("a[href] > span.title"):
        try:
            target = official_url(a.parent["href"], url)
        except ValueError:
            continue
        if urlsplit(target).path.startswith(("/actualitat/", "/temes/", "/ajuntament/")):
            chosen.setdefault(target, clean(a.get_text(" ", strip=True)))
    return list(chosen)


_PUBLICATION_LABEL = re.compile(
    r"^(?:(?:data de )?publicaci[oó]|publica(?:t|da)(?: el)?)"
    r"(?:\s*:\s*|\s+)",
    re.IGNORECASE,
)
_WEEKDAYS = "dilluns|dimarts|dimecres|dijous|divendres|dissabte|diumenge"
_LOCAL_DATE = re.compile(
    rf"(?:({_WEEKDAYS}),\s*)?(\d{{1,2}})\s+d(?:e\s+|['’])("
    + "|".join(MONTHS)
    + r")\s+(?:de\s+|del\s+|d['’])(\d{4})",
    re.IGNORECASE,
)


def _publication_date(text, timezone):
    value = clean(text)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            return None
    if re.match(r"\d{4}-\d{2}-\d{2}[Tt ]", value):
        try:
            stamp = datetime.fromisoformat(value)
        except ValueError:
            return None
        if stamp.utcoffset() is not None:
            return stamp.astimezone(timezone).date().isoformat()
        return None
    if match := _LOCAL_DATE.fullmatch(value):
        try:
            return date(
                int(match[4]), MONTHS.index(match[3].lower()) + 1, int(match[2])
            ).isoformat()
        except ValueError:
            return None
    return None


def published_html(raw, timezone="Europe/Madrid"):
    soup = BeautifulSoup(raw, "html.parser")
    tz = ZoneInfo(timezone)
    explicit = soup.select(
        'meta[property="article:published_time"], meta[itemprop="datePublished"], '
        'time[itemprop="datePublished"], main .published, main .data-publicacio'
    )

    def value(tag):
        return clean(tag.get("content") or tag.get("datetime") or tag.get_text(" ", strip=True))

    def resolve(values):
        return {day for text in values if (day := _publication_date(text, tz)) is not None}

    days = resolve(_PUBLICATION_LABEL.sub("", value(tag)) for tag in explicit)
    if days:
        return next(iter(days)) if len(days) == 1 else None
    labelled = soup.select(
        "main .date, main .data, main .detall-data, article .date, article .data"
    )
    days = resolve(
        _PUBLICATION_LABEL.sub("", text)
        for tag in labelled
        if _PUBLICATION_LABEL.match(text := value(tag))
    )
    if days:
        return next(iter(days)) if len(days) == 1 else None

    # Cardedeu uses its own short date line immediately after the article heading.
    # Accept only a bare calendar date in that header, not a labelled event/date elsewhere.
    heading = soup.select_one("main h1") or soup.find("h1")
    if heading:
        for sibling in heading.next_siblings:
            if isinstance(sibling, str):
                continue
            if sibling.name == "div" and "date" in sibling.get("class", []):
                raw_date = value(sibling)
                if _LOCAL_DATE.fullmatch(raw_date) or re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date):
                    return _publication_date(raw_date, tz)
            break
    return None


def chunks(text, size=1200):
    """Split whitespace-delimited prose without dropping content."""
    block = []
    count = 0
    for word in text.split():
        if block and count + len(word) + 1 > size:
            yield " ".join(block)
            block, count = [], 0
        block.append(word)
        count += len(word) + 1
    if block:
        yield " ".join(block)


@dataclass
class OcrBudget:
    pages_remaining: int = 90
    deadline: float | None = None

    def __post_init__(self):
        if self.deadline is None:
            self.deadline = time.monotonic() + 8 * 60

    def claim(self):
        if self.pages_remaining <= 0 or self.seconds_left() <= 0:
            return False
        self.pages_remaining -= 1
        return True

    def seconds_left(self):
        return max(0.0, self.deadline - time.monotonic())


def read_pdf(raw, *, ocr=True, max_pages=500, language="cat", runner=subprocess.run, budget=None):
    """Return one record per PDF page, including empty/unreadable and budget overflows."""
    budget = budget if budget is not None else OcrBudget()
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "doc.pdf"
        path.write_bytes(raw)

        def run(*cmd, timeout=60):
            res = runner(cmd, check=True, timeout=timeout, capture_output=True)
            return res.stdout.decode("utf-8", errors="replace")

        out = run("pdftotext", "-layout", "-enc", "UTF-8", str(path), "-")
        pages = out.removesuffix("\f").split("\f")
        for n, body in enumerate(pages, 1):
            text = clean(body)
            if n > max_pages:
                yield n, "", "page_limit"
                continue
            if len(text) >= 80:
                yield n, text, "native"
                continue
            if not ocr:
                yield n, "", "needs_ocr"
                continue
            if not budget.claim():
                yield n, "", "ocr_budget"
                continue
            prefix = str(Path(work) / "scan")
            try:
                run(
                    "pdftoppm",
                    "-scale-to",
                    "2100",
                    "-f",
                    str(n),
                    "-l",
                    str(n),
                    "-singlefile",
                    "-png",
                    str(path),
                    prefix,
                    timeout=min(20, budget.seconds_left()),
                )
                scan = clean(
                    run(
                        "tesseract",
                        prefix + ".png",
                        "stdout",
                        "-l",
                        language,
                        timeout=min(20, budget.seconds_left()),
                    )
                )
            except (OSError, subprocess.SubprocessError):
                yield n, "", "ocr_failed"
                continue
            yield n, scan if len(scan) >= 80 else "", "ocr" if len(scan) >= 80 else "unreadable"


def inventory(db, town, month, *, limit=160, timezone="Europe/Madrid"):
    """Read the latest revision per URL; a correction can move it to a different month."""
    first_date = date.fromisoformat(month + "-01")
    start = datetime(first_date.year, first_date.month, 1, tzinfo=ZoneInfo(timezone))
    after = start.replace(year=start.year + start.month // 12, month=start.month % 12 + 1)
    rows = db.execute(
        """SELECT v.url, v.published, v.seen, v.digest, v.title, v.parent, v.excerpt
           FROM versions v
           WHERE v.town = ?
             AND (
                 substr(v.published,1,7) = ?
                 OR (
                     coalesce(v.published, '') = ''
                     AND (
                         SELECT earliest.seen FROM versions earliest
                         WHERE earliest.town=v.town AND earliest.url=v.url
                         ORDER BY earliest.revision LIMIT 1
                     ) >= ?
                     AND (
                         SELECT earliest.seen FROM versions earliest
                         WHERE earliest.town=v.town AND earliest.url=v.url
                         ORDER BY earliest.revision LIMIT 1
                     ) < ?
                 )
             )
             AND NOT EXISTS (
                 SELECT 1 FROM versions n
                 WHERE n.town=v.town AND n.url=v.url AND n.revision>v.revision
             )
           ORDER BY coalesce(v.published, substr(v.seen,1,10)) DESC, v.url
           LIMIT ?""",
        town,
        month,
        start.astimezone(UTC).isoformat(),
        after.astimezone(UTC).isoformat(),
        limit + 1,
    )
    return rows[:limit], len(rows) > limit


def load_inventory(town, month, path):
    class ReadOnly:
        def __init__(self, path):
            self.db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
            self.db.row_factory = sqlite3.Row

        def execute(self, query, *params):
            return [dict(row) for row in self.db.execute(query, params)]

        def close(self):
            self.db.close()

    if path:
        reader = ReadOnly(path)
    elif os.getenv("D1_READ_TOKEN"):
        reader = D1(read_only=True)
    else:
        return [], [{"issue": "daily_ledger_unavailable"}]
    try:
        rows, overflow = inventory(reader, town, month, timezone=config(town)["timezone"])
        return rows, [{"issue": "ledger_limit"}] if overflow else []
    finally:
        reader.close()


def configured_inputs(cfg, month, fetch, coverage):
    """Seed from feeds/searches, retaining published date separately from seen date."""
    tz = ZoneInfo(cfg["timezone"])
    first = date.fromisoformat(month + "-01")
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    output = {}
    for source in cfg["feeds"]:
        url = official_url(source["url"])
        try:
            kind = source["kind"]
            if kind == "page":
                output[url] = None
                continue
            cursor = url
            if kind == "bopb":
                cursor += "?" + urlencode(
                    {
                        "bopb_cerca[dataInici]": first.strftime("%d-%m-%Y"),
                        "bopb_cerca[dataFinal]": last.strftime("%d-%m-%Y"),
                        "bopb_cerca[paraulaClau]": source.get("query") or cfg["name"],
                    }
                )
            seen = set()
            while cursor and cursor not in seen and len(seen) < 6:
                seen.add(cursor)
                raw = fetch(cursor)
                if kind == "rss":
                    items, cursor = feed(raw, cursor, tz)
                elif kind == "etauler":
                    items = [
                        (row["url"], row["published"]) for row in parse_etauler_rss(raw, cursor, tz)
                    ]
                    cursor = None
                else:
                    rows, cursor = parse_bopb_search(
                        raw, cursor, source.get("query") or cfg["name"]
                    )
                    items = [(row["url"], row["published"]) for row in rows]
                for item, published in items:
                    if not published or published.startswith(month):
                        output[official_url(item)] = published
                if items and all(pub and pub < first.isoformat() for _, pub in items):
                    cursor = None
            if cursor:
                coverage.append({"url": url, "issue": "feed_limit_or_loop"})
            if kind != "bopb":
                coverage.append({"url": url, "issue": "feed_history_not_guaranteed"})
        except (
            ValueError,
            OSError,
            RuntimeError,
            TypeError,
            KeyError,
            ParseError,
            httpx.HTTPError,
        ) as err:
            coverage.append({"url": url, "issue": type(err).__name__})
    for source in cfg.get("manual", []):
        coverage.append({"url": official_url(source["url"]), "issue": "not_auto_discovered"})
    return output


def attachment_links(raw, url):
    soup = BeautifulSoup(raw, "html.parser")
    main = soup.find("main") or soup.find("article") or soup
    for anchor in main.select("a[href]"):
        target = urljoin(url, anchor["href"].strip())
        label = clean(anchor.get_text(" ", strip=True))
        if not (
            urlsplit(target).path.lower().endswith(".pdf")
            or "application/pdf" in (anchor.get("type") or "").lower()
            or "pdf" in label.lower().split()
            or (
                urlsplit(target).hostname == "bop.diba.cat"
                and urlsplit(target).path.startswith(("/anunci/descarrega-pdf/", "/cve/"))
            )
        ):
            continue
        try:
            yield official_url(target), label
        except ValueError:
            continue


def html_passages(raw, url):
    title, flat, _ = article_html(raw, url)
    soup = BeautifulSoup(raw, "html.parser")
    root = soup.find("main") or soup.find("article")
    root = root.select_one(".ddbbtext") or root
    for junk in root.select("script,style,nav,form,header,footer,.breadcrumb,[aria-hidden=true]"):
        junk.decompose()
    prose = []
    for p in root.select("p, li, td"):
        if p.find(["p", "li", "td"]):
            continue
        value = clean(p.get_text(" ", strip=True))
        if len(value) >= 28:
            prose.extend(chunks(value))
    return title, prose or list(chunks(flat))


def _without_excluded_sources(documents, passages, excluded_urls, resolved_aliases=None):
    if not excluded_urls:
        return documents, passages
    # Propagate exclusions through already observed redirect aliases before discarding them.
    redirects = set(resolved_aliases or ())
    redirects.update((doc["url"], doc.get("effective_url") or doc["url"]) for doc in documents)
    size = 0
    while size != len(excluded_urls):
        size = len(excluded_urls)
        for url, final in redirects:
            if url in excluded_urls or final in excluded_urls:
                excluded_urls.update((url, final))
    kept = [doc for doc in documents if doc["url"] not in excluded_urls]
    for doc in kept:
        if doc.get("parent") in excluded_urls:
            # Keep the attachment's role and contextual date, never the private parent URL.
            doc["parent"] = None
    return kept, [p for p in passages if p.url not in excluded_urls]


def collect_evidence(
    cfg,
    month,
    fetch,
    *,
    seeds=(),
    dossiers=(),
    captured_at=None,
    ocr=True,
    max_documents=90,
    max_pages=500,
    max_search=15,
    language="cat",
    snapshots=(),
    ocr_budget=None,
    excluded_urls=None,
    skip_urls=frozenset(),
    pdf_captures=None,
    resolved_aliases=None,
):
    pdf_captures = pdf_captures if pdf_captures is not None else {}
    resolved_aliases = resolved_aliases if resolved_aliases is not None else set()
    ocr_budget = ocr_budget if ocr_budget is not None else OcrBudget()
    captured = captured_at or datetime.now(UTC).isoformat()
    coverage, documents, passages = [], [], []
    inputs = {official_url(seed): None for seed in seeds}
    prior = {}
    if not inputs:
        for v in snapshots:
            try:
                prior.setdefault(official_url(v["url"]), v)
            except ValueError:
                coverage.append({"issue": "ledger_url_not_allowlisted"})
        inputs = {url: v["published"] for url, v in prior.items()}
        for url, pub in configured_inputs(cfg, month, fetch, coverage).items():
            if url not in inputs or not inputs[url]:
                inputs[url] = pub
    queued = deque(
        (url, pub, prior.get(url, {}).get("parent"), prior.get(url, {}).get("title"), 0)
        for url, pub in inputs.items()
    )
    for topic in dossiers:
        url = search_url(topic)
        try:
            hits = search_results(fetch(url), url)
            if not hits:
                coverage.append({"url": url, "issue": "search_no_hits"})
            elif len(hits) > max_search:
                coverage.append({"url": url, "issue": "search_limit"})
            queued.extend((hit, inputs.get(hit), None, None, 0) for hit in hits[:max_search])
        except (
            ValueError,
            OSError,
            RuntimeError,
            TypeError,
            KeyError,
            subprocess.SubprocessError,
            httpx.HTTPError,
        ) as err:
            coverage.append({"url": url, "issue": type(err).__name__})
    visited = set()
    privacy = Counter()
    attachment_scope = 0
    excluded_urls = excluded_urls if excluded_urls is not None else set()
    while queued and len(visited) < max_documents:
        url, pub, parent, label, depth = queued.popleft()
        if url in visited or url in skip_urls or url in excluded_urls:
            continue
        visited.add(url)
        try:
            raw = fetch(url)
            effective = getattr(fetch, "effective_urls", {}).get(url, url)
            if effective != url:
                resolved_aliases.add((url, effective))
            if effective in excluded_urls:
                excluded_urls.add(url)
                continue
            digest = hashlib.sha256(raw).hexdigest()
            date_origin = "parent_date" if parent and pub else None
            document_coverage = []
            start = len(passages)
            filtered = False
            if b"%PDF-" in raw[:1024]:
                title = label or urlsplit(url).path.rsplit("/", 1)[-1]
                if not is_public(title):
                    privacy["privacy_excluded_document"] += 1
                    excluded_urls.update((url, effective))
                    continue
                # Share verified extraction and page quality, not a notice's URL/date.
                capture = (effective, digest)
                if capture not in pdf_captures:
                    extracted = []
                    for n, text, how in read_pdf(
                        raw,
                        ocr=ocr,
                        max_pages=max_pages,
                        language=language,
                        budget=ocr_budget,
                    ):
                        if text and not is_public(text):
                            privacy["privacy_excluded_page"] += 1
                            filtered = True
                            continue
                        if not text:
                            document_coverage.append({"url": url, "page": n, "issue": how})
                        extracted.append((n, tuple(chunks(text)), how))
                    if filtered and not any(parts for _, parts, _ in extracted):
                        excluded_urls.update((url, effective))
                        continue
                    pdf_captures[capture] = extracted
                if not pub:
                    document_coverage.append({"url": url, "issue": "publication_date_unknown"})
                pages = []
                for n, parts, how in pdf_captures[capture]:
                    pages.append({"page": n, "method": how})
                    for part in parts:
                        passages.append(Passage(url, title, captured, digest, part, n, pub, how))
            else:
                if urlsplit(url).path.lower().endswith(".pdf"):
                    raise ValueError("La resposta no era un PDF")
                pages = []
                title, prose = html_passages(raw, effective)
                if not is_public(title):
                    privacy["privacy_excluded_document"] += 1
                    excluded_urls.update((url, effective))
                    # Only inspect links in the HTML already in memory; do not recurse or fetch.
                    if depth < 1 and next(attachment_links(raw, effective), None) is not None:
                        attachment_scope += 1
                    continue
                live_pub = published_html(raw, cfg.get("timezone", "Europe/Madrid"))
                if pub and live_pub and pub != live_pub:
                    document_coverage.append(
                        {
                            "url": url,
                            "issue": "publication_date_conflict",
                            "inventory_date": pub,
                            "source_date": live_pub,
                        }
                    )
                    pub, date_origin = None, "conflict"
                else:
                    pub = live_pub or pub
                for part in prose:
                    if not is_public(part):
                        privacy["privacy_excluded_block"] += 1
                        filtered = True
                        continue
                    passages.append(Passage(url, title, captured, digest, part, published=pub))
                if filtered and len(passages) == start:
                    excluded_urls.update((url, effective))
                    # Only inspect links in the HTML already in memory; do not recurse or fetch.
                    if depth < 1 and next(attachment_links(raw, effective), None) is not None:
                        attachment_scope += 1
                    continue
                if not pub:
                    document_coverage.append({"url": url, "issue": "publication_date_unknown"})
                if depth < 1:
                    candidates = list(attachment_links(raw, effective))
                    # An edict can use a separate API descriptor for attachments.
                    if urlsplit(url).hostname == "tauler.seu-e.cat":
                        query = parse_qs(urlsplit(url).query)
                        if query.get("idEdicte") and query.get("idEns"):
                            document_coverage.append(
                                {"url": url, "issue": "verify_etauler_api_attachments"}
                            )
                    queued.extend(
                        (link, pub, url, sublabel, depth + 1) for link, sublabel in candidates
                    )
            coverage.extend(document_coverage)
            documents.append(
                {
                    "url": url,
                    "effective_url": effective,
                    "title": title,
                    "published": pub,
                    "captured_at": captured,
                    "sha256": digest,
                    "parent": parent,
                    "is_attachment": parent is not None,
                    "relation_date": date_origin,
                    "daily_capture": (
                        {"seen": prior[url]["seen"], "digest": prior[url]["digest"]}
                        if url in prior
                        else None
                    ),
                    "edition": "unknown"
                    if not pub
                    else (
                        "current"
                        if pub.startswith(month)
                        else "background"
                        if pub[:7] < month
                        else "later"
                    ),
                    "pages": pages,
                }
            )
        except (
            ValueError,
            OSError,
            RuntimeError,
            TypeError,
            KeyError,
            subprocess.SubprocessError,
            httpx.HTTPError,
        ) as err:
            coverage.append({"url": url, "issue": type(err).__name__})
            if url in prior:
                # The daily database deliberately stores an excerpt, not the complete
                # source. Never feed an unreadable or unverifiable excerpt to redaction.
                coverage.append({"url": url, "issue": "ledger_excerpt_not_full_source"})
    documents, passages = _without_excluded_sources(
        documents, passages, excluded_urls, resolved_aliases
    )
    pending = {entry[0] for entry in queued} - visited - skip_urls - excluded_urls
    if pending:
        coverage.append({"issue": "document_limit", "remaining": len(pending)})
    coverage = [row for row in coverage if row.get("url") not in excluded_urls]
    # Never attach the rejected text, page number, URL or a per-document identifier.
    coverage.extend({"issue": reason, "count": count} for reason, count in sorted(privacy.items()))
    if attachment_scope:
        coverage.append(
            {
                "issue": "privacy_parent_attachments_not_reviewed",
                "kind": "scope_limit",
                "count": attachment_scope,
            }
        )
    return documents, passages, coverage


def collect_history(
    cfg,
    month,
    fetch,
    aliases,
    captured,
    ocr,
    language,
    known,
    ocr_budget,
    *,
    excluded_urls=None,
    pdf_captures=None,
    resolved_aliases=None,
):
    seeds, limited, known_urls = [], [], {doc["url"] for doc in known}
    for alias in aliases:
        url = search_url(alias)
        try:
            hits = search_results(fetch(url), url)
            if len(hits) > 8:
                limited.append({"url": url, "issue": "history_search_limited"})
            seeds.extend([hit for hit in hits[:8] if hit not in known_urls])
        except (ValueError, OSError, RuntimeError, httpx.HTTPError):
            limited.append({"url": url, "issue": "history_search_failed"})
    if not seeds:
        return [], [], limited
    docs, passages, coverage = collect_evidence(
        cfg,
        month,
        fetch,
        seeds=seeds,
        captured_at=captured,
        ocr=ocr,
        language=language,
        max_documents=30,
        ocr_budget=ocr_budget,
        excluded_urls=excluded_urls,
        # Also deduplicate attachments discovered while traversing newly found notices.
        skip_urls=known_urls,
        pdf_captures=pdf_captures,
        resolved_aliases=resolved_aliases,
    )
    return docs, passages, [*limited, *coverage]


def merge_history_evidence(
    documents,
    passages,
    history_documents,
    history_passages,
    *,
    excluded_urls=None,
    resolved_aliases=None,
):
    """Keep provenance from the primary collection when search re-finds a document."""
    known = {doc["url"] for doc in documents}
    novel = {doc["url"] for doc in history_documents} - known
    merged = [*documents, *(doc for doc in history_documents if doc["url"] in novel)]
    # An excluded parent may only have been encountered in the history search.
    return _without_excluded_sources(
        merged,
        [*passages, *(part for part in history_passages if part.url in novel)],
        excluded_urls,
        resolved_aliases,
    )


def _normalized(value):
    return " ".join(
        "".join(
            ch
            for ch in unicodedata.normalize("NFD", value.casefold())
            if unicodedata.category(ch) != "Mn"
        ).split()
    )


def suggest_dossiers(documents, month, *, limit=6):
    """Generate tentative aliases from recurring title phrases, never topic constants."""
    glue = frozenset(
        {
            "a",
            "al",
            "amb",
            "de",
            "del",
            "dels",
            "el",
            "els",
            "en",
            "i",
            "la",
            "les",
            "per",
            "que",
            "un",
            "una",
            "l",
            "s",
            "d",
        }
    )
    counts = Counter()
    meaningful = {}
    for doc in documents:
        # Private parent URLs can be removed without turning their annexes into notices.
        if doc.get("is_attachment") or doc.get("parent"):
            continue
        if not (doc.get("published") or "").startswith(month):
            continue
        words = re.findall(r"[^\W\d_]+", _normalized(doc["title"]))
        candidates = {}
        for n in (3, 4):
            for i in range(len(words) - n + 1):
                phrase = tuple(words[i : i + n])
                core = sum(len(w) >= 3 and w not in glue for w in phrase)
                if core >= 2 and phrase[0] not in glue and phrase[-1] not in glue:
                    term = " ".join(phrase)
                    candidates[term] = core
        counts.update(candidates.keys())
        meaningful.update(candidates)
    ranked = sorted(counts, key=lambda a: (-counts[a], -meaningful[a], -len(a), a))
    selected = []
    for alias in ranked:
        if counts[alias] < 2:
            continue
        if not any(alias in old or old in alias for old in selected):
            selected.append(alias)
        if len(selected) >= limit:
            break
    return selected


def retrieve(passages, dossiers, month, *, per_dossier=16):
    """Find exact dossier mentions; related geography or category alone is not evidence."""
    usable = [p for p in passages if not p.published or p.published[:7] <= month]
    if not dossiers:
        usable = [p for p in usable if p.published and p.published.startswith(month)]
        # First passage per document, not a bulk dump and not a completeness claim.
        return list(dict.fromkeys(p.url for p in usable))[:per_dossier], []
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE VIRTUAL TABLE index_text USING fts5(title, body, tokenize='unicode61')")
        db.executemany(
            "INSERT INTO index_text(title,body) VALUES (?,?)", [(p.title, p.text) for p in usable]
        )
        results, missing = [], []
        for alias in dossiers:
            phrase = '"' + alias.replace('"', '""') + '"'
            rows = db.execute(
                "SELECT rowid, bm25(index_text, 1.0, 2.0) "
                "FROM index_text WHERE index_text MATCH ? ORDER BY 2, rowid",
                (phrase,),
            ).fetchall()
            by_url = {}
            seen_per_doc = {}
            for row, _ in rows:
                p = usable[row - 1]
                bucket = by_url.setdefault(p.url, [])
                seen_per_doc.setdefault(p.url, []).append(row - 1)
                if len(bucket) < 3 and len(p.text) >= 55:
                    bucket.append(p.id)
            # Include the document's lead and neighboring context for current-month matches.
            # A matching title alone does not establish support: the redactor still cites the text.
            for url, hits in seen_per_doc.items():
                lead = next(
                    (
                        p
                        for p in usable
                        if p.url == url
                        and p.published
                        and p.published.startswith(month)
                        and len(p.text) >= 55
                    ),
                    None,
                )
                if lead and lead.id not in by_url[url]:
                    by_url[url].insert(0, lead.id)
                if not by_url[url]:
                    by_url[url].append(usable[hits[0]].id)
            if not by_url:
                missing.append(alias)
            # Round-robin across documents so one long PDF cannot crowd out its antecedent.
            ordered = [v[i] for i in range(3) for v in by_url.values() if len(v) > i]
            results.extend(ordered[:per_dossier])
    return list(dict.fromkeys(results)), missing


def selected_passages(
    passages, dossiers, month, *, include_month=False, max_monthly_documents=40, coverage=None
):
    """Monthly coverage includes unique stories; dossier aliases only add context."""
    indexed = {p.id: p for p in passages}
    selected = {}
    missing = []
    evaluated = {}
    if include_month or not dossiers:
        monthly = {}
        for p in passages:
            if p.published and p.published.startswith(month):
                monthly.setdefault(p.url, []).append(p)
                if p.page:
                    evaluated.setdefault(p.url, set()).add(p.page)
        if coverage is not None and len(monthly) > max_monthly_documents:
            coverage.append(
                {
                    "issue": "monthly_editorial_budget",
                    "remaining": len(monthly) - max_monthly_documents,
                }
            )
        for i, group in enumerate(monthly.values()):
            if i >= max_monthly_documents:
                break
            lead = next((p for p in group if len(p.text) >= 55), group[0])
            selected[lead.id] = lead
    if dossiers:
        keys, missing = retrieve(passages, dossiers, month)
        for key in keys:
            selected.setdefault(key, indexed[key])
    if coverage is not None:
        pages_selected = {}
        for passage in selected.values():
            if passage.page:
                pages_selected.setdefault(passage.url, set()).add(passage.page)
        # Accounts for partial PDFs found by dossier search, without warning on
        # irrelevant older PDFs or counting monthly PDFs a second time.
        additional_pdfs = pages_selected.keys() - evaluated.keys()
        if additional_pdfs:
            for passage in passages:
                if passage.page and passage.url in additional_pdfs:
                    evaluated.setdefault(passage.url, set()).add(passage.page)
        for url, pages in evaluated.items():
            omitted = pages - pages_selected.get(url, set())
            if omitted:
                coverage.append(
                    {"url": url, "pages": sorted(omitted), "issue": "pdf_pages_not_selected"}
                )
    return list(selected.values()), missing


def verified_claims(suggested, passages):
    """Verify provenance and literal citation, never claim automatic factual entailment."""
    indexed = {p.id: p for p in passages}
    accepted, problems = [], []
    for c in suggested.claims:
        p = indexed.get(c.evidence_id)
        if p is None or c.quote not in p.text:
            problems.append({"issue": "unmatched_quote", "evidence_id": c.evidence_id})
            continue
        if not is_public(c.text) or not is_public(c.quote):
            problems.append({"issue": "privacy_filter", "evidence_id": c.evidence_id})
            continue
        # Deterministic guard for unsupported numeric additions, not semantic verification.
        if set(re.findall(r"\d+", c.text)) - set(re.findall(r"\d+", c.quote)):
            problems.append({"issue": "unsupported_numbers", "evidence_id": c.evidence_id})
            continue
        accepted.append(
            {
                **c.model_dump(),
                "citation": p.citation,
                "review": "provenance_only",
            }
        )
    return accepted, problems


def build_preview(town, month, documents, selected, coverage, *, captured_at, suggested=None):
    claims, problems = verified_claims(suggested or SuggestedClaims(claims=[]), selected)
    scope_codes = {
        "feed_history_not_guaranteed",
        "not_auto_discovered",
        "pdf_pages_not_selected",
        "pdf_native_layer_unverified",
        "privacy_parent_attachments_not_reviewed",
    }
    selected_native = {p.url for p in selected if p.page and p.method == "native"}
    native_captures = {}
    for doc in documents:
        url = doc["url"]
        if url in selected_native and doc.get("pages"):
            native_captures.setdefault(
                (doc.get("effective_url") or url, doc.get("sha256") or url), url
            )
    pdf_limits = [
        {"url": url, "issue": "pdf_native_layer_unverified"}
        for url in sorted(native_captures.values())
    ]
    coverage = [
        {**item, "kind": "scope_limit" if item["issue"] in scope_codes else "incident"}
        for item in [*coverage, *problems, *pdf_limits]
    ]
    return {
        "town": town,
        "month": month,
        "captured_at": captured_at,
        "documents": documents,
        "coverage": coverage,
        "claims": claims,
        "status": "incomplete"
        if any(item["kind"] == "incident" for item in coverage)
        else "review_required",
        "evidence": [dict(asdict(p), id=p.id, citation=p.citation) for p in selected],
    }


def render_preview(data):
    def link(url, label):
        return f'<a href="{escape(url, quote=True)}">{escape(label)}</a>'

    title = f"Cardedeu en Clar · {data['month']} · Esborrany privat"
    text = [
        "<!doctype html><html lang='ca'><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        "<meta name='robots' content='noindex,nofollow'>",
        f"<title>{escape(title)}</title>",
        (
            "<style>body{font:1.04rem/1.6 system-ui;max-width:65ch;margin:2rem auto;"
            "padding:0 1rem}blockquote{margin:1rem 0;padding-left:1rem;"
            "border-left:4px solid #999}a{word-break:break-word}li{margin:.5rem 0}</style>"
        ),
        f"<main><h1>{escape(title)}</h1>",
        (
            "<p>No publicat. Les cites coincideixen amb els fragments indicats; "
            "les conclusions s’han de revisar abans de publicar.</p>"
        ),
        "<h2>Proposta de text</h2>",
    ]
    if not data["claims"]:
        text.append("<p>Encara no s’ha redactat cap afirmació amb cites.</p>")
    for c in data["claims"]:
        text.append(f"<p>{escape(c['text'])} {link(c['citation'], 'Font')}</p>")
        text.append(
            f"<details><summary>Cita de suport</summary>"
            f"<blockquote>{escape(c['quote'])}</blockquote></details>"
        )
    text.append("<h2>Dossier de fonts</h2>")
    for p in data["evidence"]:
        date_label = p["published"] or "data de publicació no establerta"
        date_label += f", pàg. {p['page']}" if p["page"] else ""
        text.append(
            f"<details><summary>{escape(p['title'])} · {escape(date_label)}</summary>"
            f"<blockquote>{escape(p['text'])}</blockquote>"
            f"<p>{link(p['citation'], 'Font oficial')} · "
            f"{escape(p['id'])}</p></details>"
        )
    text.append("<h2>Cobertura i pendents</h2><ul>")
    for item in data["coverage"]:
        suffix = f" · pàg. {item['page']}" if item.get("page") else ""
        if item.get("pages"):
            suffix = " · pàgines " + ", ".join(str(n) for n in item["pages"])
        if item.get("count"):
            suffix += f" · recompte: {item['count']}"
        url = item.get("url")
        detail = f" · {link(url, 'font')}" if url else ""
        category = "Límit d’abast: " if item.get("kind") == "scope_limit" else "Incidència: "
        text.append(f"<li>{escape(category + item['issue'] + suffix)}{detail}</li>")
    text.append("</ul></main></html>")
    return "\n".join(text) + "\n"


def private_directory(path):
    base = VAR.resolve() / "private"
    target = path.resolve()
    allowed = [base]
    if os.getenv("RUNNER_TEMP"):
        runner = Path(os.environ["RUNNER_TEMP"]).resolve()
        if not runner.is_relative_to(VAR.parent):
            allowed.append(runner / "enclar-private")
    if not any(target.is_relative_to(parent) and target != parent for parent in allowed):
        raise ValueError("La previsualització requereix var/private o RUNNER_TEMP/enclar-private")
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    target.chmod(0o700)
    return target


def private_write(path, content):
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as f:
        temp = Path(f.name)
        try:
            f.write(content)
            f.close()
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("town")
    parser.add_argument("--month", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", action="append", default=[])
    parser.add_argument("--dossier", action="append", default=[])
    parser.add_argument("--claims", type=Path)
    parser.add_argument("--ledger", type=Path)
    parser.add_argument("--no-ocr", action="store_true")
    parser.add_argument("--ocr-language", default="cat")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", args.month):
        parser.error("Mes invàlid: AAAA-MM")
    target = private_directory(args.output)
    captured = datetime.now(UTC).isoformat()
    month_wide = not args.seed and not args.dossier
    snapshots, ledger_problems = [], []
    if not args.seed:
        try:
            snapshots, ledger_problems = load_inventory(args.town, args.month, args.ledger)
        except (ValueError, OSError, RuntimeError, KeyError, sqlite3.Error, httpx.HTTPError):
            ledger_problems = [{"issue": "daily_ledger_read_failed"}]
    web = OfficialWeb()
    ocr_budget = OcrBudget()
    excluded_urls = set()  # Per-run privacy bookkeeping, never part of the dossier.
    pdf_captures, resolved_aliases = {}, set()
    try:
        settings = config(args.town)
        docs, passages, coverage = collect_evidence(
            settings,
            args.month,
            web,
            seeds=args.seed,
            dossiers=args.dossier,
            captured_at=captured,
            ocr=not args.no_ocr,
            language=args.ocr_language,
            snapshots=snapshots,
            ocr_budget=ocr_budget,
            excluded_urls=excluded_urls,
            pdf_captures=pdf_captures,
            resolved_aliases=resolved_aliases,
        )
        if month_wide:
            aliases = suggest_dossiers(docs, args.month)
            if aliases:
                extras = collect_history(
                    settings,
                    args.month,
                    web,
                    aliases,
                    captured,
                    not args.no_ocr,
                    args.ocr_language,
                    docs,
                    ocr_budget,
                    excluded_urls=excluded_urls,
                    pdf_captures=pdf_captures,
                    resolved_aliases=resolved_aliases,
                )
                docs, passages = merge_history_evidence(
                    docs,
                    passages,
                    extras[0],
                    extras[1],
                    excluded_urls=excluded_urls,
                    resolved_aliases=resolved_aliases,
                )
                coverage.extend(extras[2])
                args.dossier = aliases
    finally:
        web.client.close()
    coverage.extend(ledger_problems)
    # The history pass can exclude aliases whose coverage was recorded in the first pass.
    coverage = [row for row in coverage if row.get("url") not in excluded_urls]
    selected, missing = selected_passages(
        passages, args.dossier, args.month, include_month=month_wide, coverage=coverage
    )
    for alias in missing:
        coverage.append({"issue": "dossier_without_exact_match", "dossier": alias})
    if not selected:
        coverage.append({"issue": "no_indexed_evidence"})
    suggested = None
    if args.claims:
        suggested = SuggestedClaims.model_validate_json(args.claims.read_text())
    preview = build_preview(
        args.town,
        args.month,
        docs,
        selected,
        coverage,
        captured_at=captured,
        suggested=suggested,
    )
    preview["dossiers"] = args.dossier
    preview["editorial_stage"] = "claim_review" if args.claims else "evidence_only"
    private_write(target / "evidence.json", json.dumps(preview, ensure_ascii=False, indent=2))
    private_write(target / "preview.html", render_preview(preview))
    print(
        f"{len(docs)} documents, {len(selected)} fragments, {len(preview['claims'])} afirmacions, "
        f"{len(preview['coverage'])} pendents. Estat: {preview['status']}."
    )


if __name__ == "__main__":
    main()
