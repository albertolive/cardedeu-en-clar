"""Read-only public sources. Link traversal stays on the configured HTTPS host."""

from __future__ import annotations

import subprocess
import time
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urldefrag, urljoin, urlsplit
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup
from defusedxml.ElementTree import fromstring

from .store import config

MAX_BYTES = 25 * 1024 * 1024
MAX_PAGES = 6
MAX_DOCS = 160
WINDOW = 42


def clean(raw):
    return " ".join(raw.split())


def link(base, href):
    # Some feeds render their scheme twice, e.g. "https, https://…".
    value = urldefrag(urljoin(base, href.strip().removeprefix("https, "))).url
    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or parts.netloc != urlsplit(base).netloc
        or parts.username
        or "\\" in value
    ):
        raise ValueError("Enllaç fora de la font")
    return value


class Web:
    def __init__(self):
        self.client = httpx.Client(
            timeout=30, headers={"User-Agent": "EnClar/1.0 (municipal bulletin reader)"}
        )

    def __call__(self, url):
        original = url
        for _ in range(5):
            time.sleep(0.35)
            with self.client.stream("GET", url) as r:
                if r.is_redirect:
                    url = link(original, r.headers["location"])
                    continue
                r.raise_for_status()
                data = bytearray()
                for chunk in r.iter_bytes(65536):
                    data.extend(chunk)
                    if len(data) > MAX_BYTES:
                        raise ValueError("Document de més de 25 MiB")
                return bytes(data)
        raise ValueError("Massa redireccions")


def article_html(raw, base):
    page = BeautifulSoup(raw.decode("utf-8"), "html.parser")
    main = page.find("main") or page.find("article")
    if not main:
        raise ValueError("No hi ha contingut principal")
    title = main.find("h1") or page.title
    title = clean(title.get_text(" ", strip=True)) if title else base
    for junk in main.select('script,style,nav,form,header,footer,.breadcrumb,[aria-hidden="true"]'):
        junk.decompose()
    docs = {}
    for node in main.select("a[href]"):
        path = node["href"]
        if urlsplit(path).path.lower().endswith(".pdf"):
            docs[link(base, path)] = clean(node.get_text(" ", strip=True)) or path.split("/")[-1]
    text = clean(main.get_text(" ", strip=True))
    if len(text) < 30:
        raise ValueError("Text buit o massa curt")
    return title, text, docs


def extract_pdf(raw, ocr=False):
    if b"%PDF-" not in raw[:1024]:
        raise ValueError("La resposta no és un PDF")
    with TemporaryDirectory() as work:
        path = Path(work) / "doc.pdf"
        path.write_bytes(raw)

        def run(*cmd):
            return subprocess.run(cmd, check=True, timeout=60, capture_output=True).stdout.decode(
                "utf-8", errors="replace"
            )

        pages = (
            run("pdftotext", "-layout", "-enc", "UTF-8", str(path), "-").rstrip("\f").split("\f")
        )
        if len(pages) > 500:
            raise ValueError("Més de 500 pàgines")
        blocks = []
        for n, body in enumerate(pages, 1):
            if ocr and not body.strip() and n <= 20:
                prefix = str(Path(work) / "scan")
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
                )
                body = run("tesseract", prefix + ".png", "stdout", "-l", "cat")
                if len(clean(body)) < 80:
                    body = ""
                else:
                    body = "[OCR, verificar] " + body
            blocks.append(f"[p. {n}] " + (clean(body) or "[sense text, revisar]"))
        result = "\n".join(blocks)
        if all("[sense text, revisar]" in b for b in blocks):
            raise ValueError("PDF sense text. Cal OCR o revisió.")
        return result


def feed(raw, base, tz):
    root = fromstring(raw)
    items = root.findall("./channel/item")
    if not items:
        raise ValueError("RSS buit o no reconegut")
    rows = []
    for item in items:
        stamp = item.findtext("pubDate")
        date = parsedate_to_datetime(stamp).astimezone(tz).date().isoformat() if stamp else None
        href = item.findtext("link")
        if not href:
            raise ValueError("Entrada sense URL")
        rows.append((link(base, href), date))
    nxt = root.find("./channel/{http://www.w3.org/2005/Atom}link[@rel='next']")
    return rows, link(base, nxt.attrib["href"]) if nxt is not None else None


def record(db, town, url, title, body, published, seen, parent=None, extra=""):
    digest = sha256((body + "\n" + extra).encode()).hexdigest()
    prior = db.execute(
        "SELECT revision,digest FROM versions WHERE town=? AND url=? ORDER BY revision DESC LIMIT 1",
        town,
        url,
    )
    if prior and prior[0]["digest"] == digest:
        return False
    revision = prior[0]["revision"] + 1 if prior else 1
    # Keep bounded excerpts privately. Never write raw documents to web/public.
    excerpt = body if len(body) <= 12000 else body[:7500] + "\n[… fragment omès …]\n" + body[-4400:]
    db.execute(
        "INSERT INTO versions(town,url,revision,digest,seen,published,title,parent,excerpt,chars) VALUES(?,?,?,?,?,?,?,?,?,?)",
        town,
        url,
        revision,
        digest,
        seen,
        published,
        title[:500],
        parent,
        excerpt,
        len(body),
    )
    return True


def collect(db, town, fetch, *, settings=None, now=None, ocr=False):
    cfg = settings or config(town)
    tz = ZoneInfo(cfg["timezone"])
    now = now or datetime.now(UTC)
    today = now.astimezone(tz).date()
    stamp = now.isoformat()
    result = {"changes": 0, "checked": 0, "errors": {}, "manual": cfg["manual"]}
    visited = set()

    def check(url, fn):
        if url in visited:
            return
        if len(visited) >= MAX_DOCS:
            result["errors"]["limit"] = "Límit de documents. Cal repassar la cobertura."
            return
        visited.add(url)
        err = None
        try:
            fn()
        except (
            ValueError,
            TypeError,
            KeyError,
            UnicodeError,
            RuntimeError,
            OSError,
            subprocess.SubprocessError,
            httpx.HTTPError,
            SyntaxError,
        ) as exc:
            err = type(exc).__name__ + ": " + str(exc)[:240]
            result["errors"][url] = err
        result["checked"] += 1
        db.execute(
            """INSERT INTO checks(town,url,last_ok,checked,error) VALUES(?,?,?,?,?)
        ON CONFLICT(town,url) DO UPDATE SET last_ok=coalesce(excluded.last_ok,checks.last_ok),
        checked=excluded.checked,error=excluded.error""",
            town,
            url,
            None if err else stamp,
            stamp,
            err,
        )

    def visit(url, published):
        def read():
            title, body, docs = article_html(fetch(url), url)
            result["changes"] += record(
                db, town, url, title, body, published, stamp, extra="\n".join(sorted(docs))
            )
            for pdf, label in docs.items():

                def read_pdf(pdf=pdf, label=label):
                    text = extract_pdf(fetch(pdf), ocr)
                    result["changes"] += record(
                        db, town, pdf, label, text, published, stamp, parent=url
                    )

                check(pdf, read_pdf)

        check(url, read)

    def scan(start):
        prior = db.execute("SELECT last_ok FROM checks WHERE town=? AND url=?", town, start)
        cutoff = today - timedelta(days=WINDOW)
        if prior and prior[0]["last_ok"]:
            cutoff = min(
                cutoff,
                datetime.fromisoformat(prior[0]["last_ok"]).astimezone(tz).date()
                - timedelta(days=1),
            )
        cursor = start
        pages = set()
        for _ in range(MAX_PAGES):
            if cursor in pages:
                raise ValueError("Paginació circular")
            pages.add(cursor)
            rows, nxt = feed(fetch(cursor), cursor, tz)
            for url, date in rows:
                if not date or date >= cutoff.isoformat():
                    visit(url, date)
            if not nxt or all(date and date < cutoff.isoformat() for _, date in rows):
                return
            cursor = nxt
        raise ValueError("Paginació incompleta; revisa els dies anteriors")

    for src in cfg["feeds"]:
        url = link(src["url"], src["url"])
        if src["kind"] == "rss":
            check(url, lambda url=url: scan(url))
        elif src["kind"] == "page":
            visit(url, None)
        else:
            raise ValueError("Font desconeguda")
    return result
