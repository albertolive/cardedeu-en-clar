"""Read-only public sources. Link traversal stays on the configured HTTPS host."""

from __future__ import annotations

import json
import re
import subprocess
import time
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urldefrag, urlencode, urljoin, urlsplit
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup
from defusedxml.ElementTree import fromstring

from .store import config
from .taxonomy import is_public, norm

MAX_BYTES = 25 * 1024 * 1024
MAX_PAGES = 6
MAX_DOCS = 220
WINDOW = 42
MAX_IMAGE_URL = 500
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".avif")
SKIP_IMAGE_PATH = re.compile(
    r"(?:logo|icon|favicon|sprite|avatar|cookie|placeholder|spacer)", re.IGNORECASE
)
COPYRIGHT_MARKER = re.compile(
    r"(?:©|\bcopyright\b|tots els drets|drets\s+d['’]autor|drets\s+reservats|"
    r"all rights reserved|\bgetty\b|shutterstock|istock|pexels|unsplash|pixabay|freepik|"
    r"adobe\s*stock|\befe\b|\bacn\b|europa\s*press|https?://|\bwww\.)",
    re.IGNORECASE,
)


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


def iso_dmy(value):
    if not value:
        return None
    match = re.search(r"(\d{2})/(\d{2})/(\d{4})", value)
    if not match:
        return None
    try:
        return datetime.strptime(match.group(0), "%d/%m/%Y").date().isoformat()
    except ValueError:
        return None


class Web:
    def __init__(self):
        self.client = httpx.Client(
            timeout=30, headers={"User-Agent": "EnClar/1.0 (municipal bulletin reader)"}
        )

    def __call__(self, url):
        original = url
        for _ in range(5):
            time.sleep(0.25)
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
    page = BeautifulSoup(raw, "html.parser")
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

        extracted = run("pdftotext", "-layout", "-enc", "UTF-8", str(path), "-")
        pages = extracted.removesuffix("\f").split("\f")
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


def parse_etauler_rss(raw, base, tz):
    root = fromstring(raw)
    items = root.findall("./channel/item")
    if not items:
        raise ValueError("RSS d'e-Tauler buit")
    rows = []
    for item in items:
        href = item.findtext("link")
        if not href:
            raise ValueError("Entrada sense URL")
        url = link(base, href)
        stamp = item.findtext("pubDate")
        date = parsedate_to_datetime(stamp).astimezone(tz).date().isoformat() if stamp else None
        title = clean(item.findtext("title") or "")
        qs = parse_qs(urlsplit(url).query)
        edict_id = (qs.get("idEdicte") or [None])[0]
        rows.append({"url": url, "id": edict_id, "title": title, "published": date})
    return rows


def parse_bopb_search(raw, base, query):
    soup = BeautifulSoup(raw, "html.parser")
    needle = norm(query)
    rows = []
    seen_urls = set()
    for card in soup.select(".card-body"):
        anchor = card.select_one("a[href*='/anunci/']")
        if not anchor:
            continue
        url = link(base, anchor["href"])
        if url in seen_urls:
            continue
        seen_urls.add(url)
        issuer = clean(anchor.get_text(" ", strip=True))
        desc = card.find("p")
        title = clean(desc.get_text(" ", strip=True)) if desc else issuer
        if needle and needle not in norm(issuer + " " + title):
            continue
        meta_text = " ".join(clean(li.get_text(" ", strip=True)) for li in card.select("li"))
        reg_match = re.search(r"Registre\s*:\s*([A-Z0-9]+)", meta_text)
        pub_date = iso_dmy(meta_text)
        rows.append(
            {
                "url": url,
                "issuer": issuer,
                "title": title,
                "published": pub_date,
                "register": reg_match.group(1) if reg_match else None,
            }
        )
    nxt = soup.select_one("a[rel='next'][href]")
    return rows, link(base, nxt["href"]) if nxt else None


def is_reusable_image(image_url, alt, base):
    if not image_url:
        return None
    try:
        resolved = link(base, image_url)
    except ValueError:
        return None
    if len(resolved) > MAX_IMAGE_URL:
        return None
    path = urlsplit(resolved).path.lower()
    if not path.endswith(IMAGE_EXTS) or SKIP_IMAGE_PATH.search(path):
        return None
    clean_alt = clean(alt or "")
    if COPYRIGHT_MARKER.search(clean_alt) or COPYRIGHT_MARKER.search(path):
        return None
    if clean_alt and not is_public(clean_alt):
        return None
    return resolved


def article_image(raw, base, enclosure=None):
    page = BeautifulSoup(raw, "html.parser")
    main = page.find("main") or page.find("article")
    display_alts = {}
    meta_by_url = {}
    main_candidates = []
    if main:
        for img in main.select("img[src]"):
            try:
                resolved = link(base, img["src"])
            except ValueError:
                continue
            alt = clean(img.get("alt") or "")
            if alt and resolved not in display_alts:
                display_alts[resolved] = alt
            evidence = [
                clean(v)
                for v in (alt, img.get("title") or "", img.get("aria-label") or "")
                if clean(v)
            ]
            fig = img.find_parent("figure")
            cap = fig.find("figcaption") if fig else None
            if cap:
                cap_text = clean(cap.get_text(" ", strip=True))
                if cap_text:
                    evidence.append(cap_text)
            meta_by_url.setdefault(resolved, []).extend(evidence)
            main_candidates.append(resolved)
    og = page.find("meta", attrs={"property": "og:image"})
    og_url = og.get("content") if og else None
    og_alt_node = page.find("meta", attrs={"property": "og:image:alt"})
    og_alt = clean(og_alt_node.get("content") or "") if og_alt_node else ""
    if og_url and og_alt:
        try:
            og_resolved = link(base, og_url)
            meta_by_url.setdefault(og_resolved, []).append(og_alt)
            display_alts.setdefault(og_resolved, og_alt)
        except ValueError:
            pass
    candidates = [c for c in (enclosure, og_url, *main_candidates) if c]
    seen = set()
    for raw_url in candidates:
        try:
            resolved = link(base, raw_url)
        except ValueError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        evidence = meta_by_url.get(resolved, [])
        if not is_reusable_image(resolved, "", base):
            continue
        if any(not is_reusable_image(resolved, item, base) for item in evidence):
            continue
        alt = display_alts.get(resolved) or None
        return resolved, alt
    return None, None


def feed_enclosures(raw, base):
    root = fromstring(raw)
    out = {}
    for item in root.findall("./channel/item"):
        href = item.findtext("link")
        enc = item.find("enclosure")
        if not href or enc is None:
            continue
        enc_url = enc.attrib.get("url")
        enc_type = (enc.attrib.get("type") or "").lower()
        if not enc_url or (enc_type and not enc_type.startswith("image/")):
            continue
        try:
            out[link(base, href)] = link(base, enc_url)
        except ValueError:
            continue
    return out


def save_media(db, town, url, image, alt=None):
    if image:
        db.execute(
            """INSERT INTO media(town,url,image,alt) VALUES(?,?,?,?)
            ON CONFLICT(town,url) DO UPDATE SET image=excluded.image,alt=excluded.alt""",
            town,
            url,
            image,
            alt,
        )
    else:
        db.execute("DELETE FROM media WHERE town=? AND url=?", town, url)


def save_meta(db, town, url, source, kind, category=None, expires=None):
    db.execute(
        """INSERT INTO metadata(town,url,source,kind,category,expires) VALUES(?,?,?,?,?,?)
        ON CONFLICT(town,url) DO UPDATE SET source=excluded.source,kind=excluded.kind,
        category=coalesce(excluded.category,metadata.category),
        expires=coalesce(excluded.expires,metadata.expires)""",
        town,
        url,
        source,
        kind,
        category,
        expires,
    )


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
            json.JSONDecodeError,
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

    def cutoff_for(url):
        prior = db.execute("SELECT last_ok FROM checks WHERE town=? AND url=?", town, url)
        cutoff = today - timedelta(days=WINDOW)
        if prior and prior[0]["last_ok"]:
            cutoff = min(
                cutoff,
                datetime.fromisoformat(prior[0]["last_ok"]).astimezone(tz).date()
                - timedelta(days=1),
            )
        return cutoff

    def visit(url, published, source="Ajuntament", kind="noticia", enclosure=None):
        def read():
            raw = fetch(url)
            title, body, docs = article_html(raw, url)
            save_meta(db, town, url, source, kind)
            if kind == "noticia":
                img, alt = article_image(raw, url, enclosure=enclosure)
                save_media(db, town, url, img, alt)
            result["changes"] += record(
                db, town, url, title, body, published, stamp, extra="\n".join(sorted(docs))
            )
            for pdf, label in docs.items():

                def read_pdf(pdf=pdf, label=label):
                    text = extract_pdf(fetch(pdf), ocr)
                    save_meta(db, town, pdf, source, "pdf")
                    result["changes"] += record(
                        db, town, pdf, label, text, published, stamp, parent=url
                    )

                check(pdf, read_pdf)

        check(url, read)

    def scan(start, source):
        cutoff_iso = cutoff_for(start).isoformat()
        cursor = start
        pages = set()
        for _ in range(MAX_PAGES):
            if cursor in pages:
                raise ValueError("Paginació circular")
            pages.add(cursor)
            raw = fetch(cursor)
            rows, nxt = feed(raw, cursor, tz)
            enclosures = feed_enclosures(raw, cursor)
            for url, date in rows:
                if not date or date >= cutoff_iso:
                    visit(
                        url,
                        date,
                        source=source,
                        kind="noticia",
                        enclosure=enclosures.get(url),
                    )
            if not nxt or all(date and date < cutoff_iso for _, date in rows):
                return
            cursor = nxt
        raise ValueError("Paginació incompleta; revisa els dies anteriors")

    def scan_etauler(src, start):
        cutoff_iso = cutoff_for(start).isoformat()
        ens = str(src["ens"])
        if not re.fullmatch(r"\d+", ens):
            raise ValueError("Identificador d'ens invàlid")
        source = src.get("source", "e-Tauler")
        rows = parse_etauler_rss(fetch(start), start, tz)
        for item in rows:
            if item["published"] and item["published"] < cutoff_iso:
                continue
            edict_id = item["id"]
            if not edict_id or not re.fullmatch(r"[A-Za-z0-9_-]+", edict_id):
                continue
            api_url = link(
                start, f"https://tauler.seu-e.cat/api/edictes/{edict_id}?ens={ens}&locale=ca"
            )

            def read_edict(item=item, api_url=api_url):
                detail = json.loads(fetch(api_url).decode("utf-8"))
                if not isinstance(detail, dict):
                    raise TypeError("Resposta d'e-Tauler invàlida")
                title = clean(detail.get("titol") or item["title"])
                desc = clean(detail.get("descripcio") or "")
                pub = iso_dmy(detail.get("data_publicacio")) or item["published"]
                expires = iso_dmy(detail.get("data_retirada"))
                cats = [
                    clean(c.get("categoria", ""))
                    for c in (detail.get("classificacions") or [])
                    if isinstance(c, dict) and c.get("concepte") == "Matèria" and c.get("categoria")
                ]
                category = cats[0] if cats else None
                body = "\n".join(
                    p
                    for p in (
                        title,
                        desc,
                        f"Matèria: {category}" if category else "",
                        f"Publicació: {pub}" if pub else "",
                        f"Exposició fins al: {expires}" if expires else "",
                    )
                    if p
                )
                save_meta(
                    db, town, item["url"], source, "edicte", category=category, expires=expires
                )
                result["changes"] += record(
                    db,
                    town,
                    item["url"],
                    title,
                    body,
                    pub,
                    stamp,
                    extra=f"{expires or ''}|{category or ''}",
                )

            check(item["url"], read_edict)

    def scan_bopb(src, start):
        cutoff = cutoff_for(start)
        source = src.get("source", "BOPB")
        query = src.get("query") or cfg["name"]
        params = urlencode(
            {
                "bopb_cerca[dataInici]": cutoff.strftime("%d-%m-%Y"),
                "bopb_cerca[dataFinal]": today.strftime("%d-%m-%Y"),
                "bopb_cerca[paraulaClau]": query,
            }
        )
        cursor = link(start, f"{start}?{params}")
        pages = set()
        seen_urls = set()
        for _ in range(MAX_PAGES):
            if cursor in pages:
                raise ValueError("Paginació circular")
            pages.add(cursor)
            rows, nxt = parse_bopb_search(fetch(cursor), cursor, query)
            for item in rows:
                if item["url"] in seen_urls:
                    continue
                seen_urls.add(item["url"])
                body = "\n".join(
                    p
                    for p in (
                        item["issuer"],
                        item["title"],
                        f"Registre BOPB: {item['register']}" if item["register"] else "",
                        f"Data de publicació: {item['published']}" if item["published"] else "",
                    )
                    if p
                )
                save_meta(db, town, item["url"], source, "anunci")
                result["changes"] += record(
                    db,
                    town,
                    item["url"],
                    item["title"],
                    body,
                    item["published"],
                    stamp,
                    extra=item["register"] or "",
                )
            if not nxt:
                return
            cursor = nxt
        raise ValueError("Paginació incompleta; revisa els dies anteriors")

    for src in cfg["feeds"]:
        url = link(src["url"], src["url"])
        source = src.get("source", "Ajuntament")
        if src["kind"] == "rss":
            check(url, lambda url=url, source=source: scan(url, source))
        elif src["kind"] == "page":
            visit(url, None, source=source, kind="pagina")
        elif src["kind"] == "etauler":
            check(url, lambda src=src, url=url: scan_etauler(src, url))
        elif src["kind"] == "bopb":
            check(url, lambda src=src, url=url: scan_bopb(src, url))
        else:
            raise ValueError("Font desconeguda")
    return result
