"""Offline regression test of generated HTML, SEO, accessibility, JSON and local links."""

import itertools
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from defusedxml.ElementTree import parse

root = Path("dist")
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
    assert viewport and "initial-scale=1" in viewport.get("content", ""), (file, "viewport incomplet")
    assert len(soup.select("h1")) == 1, file

    levels = [int(h.name[1]) for h in soup.find_all(re.compile(r"^h[1-6]$"))]
    for prev, curr in itertools.pairwise(levels):
        assert curr <= prev + 1, (file, f"salt de capçalera h{prev}->h{curr}")

    for img in soup.select("img"):
        assert img.get("width") and img.get("height"), (file, "img sense width/height", img.get("src"))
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
