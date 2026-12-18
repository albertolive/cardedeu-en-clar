"""Offline regression test of generated HTML, SEO, accessibility, JSON and local links."""

import itertools
import json
import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from defusedxml.ElementTree import parse


def origin(parts):
    host = parts.hostname
    if host and not host.isascii():
        name = unicodedata.normalize("NFC", host)
        try:
            ascii_host = name.encode("idna")
            # Python's stdlib IDNA mapping can be lossy compared with WHATWG.
            # Do not silently equate those names; use explicit ASCII/Punycode.
            if ascii_host.decode("idna") != name:
                raise ValueError
        except ValueError:
            raise ValueError("IDN ambigu: posa el domini ASCII/Punycode a SITE_URL") from None
        host = ascii_host.decode("ascii")
    default_port = {"http": 80, "https": 443}.get(parts.scheme)
    return parts.scheme, host, parts.port if parts.port is not None else default_port


root = Path("dist")
site_url = os.environ.get("SITE_URL", "").strip()
configured = bool(site_url or list(root.glob("*/rss.xml")))
pages = sorted(root.rglob("*.html"))
assert pages and (root / "index.html").exists(), "Falta dist/index.html"
assert (root / "robots.txt").is_file(), "Falta dist/robots.txt"
assert (root / "sitemap.xml").is_file(), "Falta dist/sitemap.xml"
assert (root / "_headers").is_file(), "Falta dist/_headers"

for file in pages:
    soup = BeautifulSoup(file.read_text(), "html.parser")
    assert soup.find("html", lang="ca") and soup.title and soup.title.string, file
    desc = soup.find("meta", attrs={"name": "description"})
    assert desc and desc.get("content", "").strip(), (file, "falta meta description")
    viewport = soup.find("meta", attrs={"name": "viewport"})
    assert viewport and "initial-scale=1" in viewport.get("content", ""), (
        file,
        "viewport incomplet",
    )
    assert len(soup.select("h1")) == 1, file

    levels = [int(h.name[1]) for h in soup.find_all(re.compile(r"^h[1-6]$"))]
    for prev, curr in itertools.pairwise(levels):
        assert curr <= prev + 1, (file, f"salt de capçalera h{prev}->h{curr}")

    for img in soup.select("img"):
        assert img.get("width") and img.get("height"), (
            file,
            "img sense width/height",
            img.get("src"),
        )
        src = img.get("src") or ""
        if src.startswith("https://"):
            assert img.get("referrerpolicy") == "no-referrer", (
                file,
                "imatge externa sense referrerpolicy=no-referrer",
                src,
            )

    for node in soup.select("a[href], img[src], link[href], script[src]"):
        path = node.get("href") or node["src"]
        if path.startswith("#"):
            assert soup.find(id=path[1:]), (file, path)
        elif path.startswith("/"):
            asset = root / urlsplit(path).path.lstrip("/")
            assert (asset / "index.html" if asset.is_dir() else asset).is_file(), (file, path)
        else:
            assert path.startswith("https://"), (file, path)
            if node.name == "a":
                rel = " ".join(node.get("rel") or [])
                assert "noopener" in rel, (file, "enllaç extern sense rel=noopener", path)

# The reader gets the complete latest approved issue without navigating through the archive.
for town_file in sorted(Path("municipis").glob("*/municipi.json")):
    folder = town_file.parent
    town = folder.name
    if town.startswith("."):
        continue  # Match src/lib/catalog.ts: hidden directories aren't municipalities.
    editions = sorted(
        ((f.stem, json.loads(f.read_text())) for f in (folder / "edicions").glob("*.json")),
        key=lambda e: e[1]["date"],
        reverse=True,
    )
    key, latest = editions[0]
    dated_path = f"/{town}/edicions/{key}/"
    dated = BeautifulSoup((root / dated_path[1:] / "index.html").read_text(), "html.parser")
    town_page = BeautifulSoup((root / town / "index.html").read_text(), "html.parser")
    assert town_page.h1.get_text(strip=True) == latest["title"], town
    nav = town_page.select_one("header nav")
    assert not nav.select(f'a[href="/{town}/actualitat/"]'), town
    assert (town_page.select_one(f'header a[href="/{town}/butlleti/"]') is not None) == bool(
        json.loads(town_file.read_text())["newsletter"]
    ), town
    assert not town_page.select(".radar-item"), town
    expected = [a["slug"] for a in latest["articles"]]
    for version in (town_page, dated):
        assert [s["id"] for s in version.select("article.story")] == expected, town
        assert [a["href"] for a in version.select("nav[aria-label] a[href^='#']")] == [
            "#" + slug for slug in expected
        ], town
        for article, story in zip(latest["articles"], version.select("article.story"), strict=True):
            assert [p.get_text(strip=True) for p in story.select("p:not(.intro)")] == article[
                "paragraphs"
            ], (town, article["slug"])
        pdfs = [a["href"] for a in version.select("main a[download]")]
        assert pdfs == ([latest["pdf"]] if latest["pdf"] else []), (town, pdfs)
        canonical = version.select('link[rel~="canonical"]')
        if configured:
            assert len(canonical) == 1, (town, "cal una única URL canònica", canonical)
            dst = urlsplit(canonical[0].get("href", ""))
            assert dst.path == dated_path, (town, canonical)
            if site_url:
                site = urlsplit(site_url)
                assert (
                    dst.username is None and dst.password is None and origin(dst) == origin(site)
                ), (town, "origen canònic diferent de SITE_URL", canonical)
        else:
            assert not canonical, (town, "URL canònica sense SITE_URL", canonical)
    official = {
        d["url"] for d in json.loads((folder / "terminis.json").read_text()) if d.get("actionable")
    }
    assert {a["href"] for a in town_page.select(".date-row .dtitle")} == official, town
    home_href = nav.select_one('a[aria-current="page"]')["href"]
    landing = root / home_href.lstrip("/") / "index.html"
    home_soup = BeautifulSoup(landing.read_text(), "html.parser")
    assert home_soup.main == town_page.main, town
    archive = BeautifulSoup((root / town / "edicions/index.html").read_text(), "html.parser")
    assert archive.select_one(f'main a.btn[href="{home_href}"]'), town
    assert [a["href"] for a in archive.select(".archive .listing")] == [
        f"/{town}/edicions/{k}/" for k, _ in editions[1:]
    ], town

for file in root.glob("*/cerca.json"):
    entries = json.loads(file.read_text())
    assert entries, (file, "índex de cerca buit")
    for result in entries:
        href = result["url"]
        if href.startswith("/"):
            assert (root / href.lstrip("/") / "index.html").exists(), (file, href)
        else:
            assert href.startswith("https://"), (file, href)

rss_files = list(root.glob("*/rss.xml"))
for file in rss_files:
    assert parse(file).find("./channel/item") is not None, file

sitemap = parse(root / "sitemap.xml")
ns = "http://www.sitemaps.org/schemas/sitemap/0.9"
root_el = sitemap.getroot()
url_nodes = list(root_el)
assert root_el.tag == f"{{{ns}}}urlset", "sitemap.xml invàlid"
assert all(
    child.tag == f"{{{ns}}}url"
    and (loc := child.find(f"{{{ns}}}loc")) is not None
    and (loc.text or "").strip().startswith("https://")
    for child in url_nodes
), "sitemap.xml amb entrades invàlides"
if rss_files:
    assert url_nodes, "sitemap.xml buit amb SITE_URL definit"

print(f"{len(pages)} pàgines revisades (HTML, SEO, capçaleres, enllaços, imatges, RSS i sitemap)")
