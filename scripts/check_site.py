"""Offline regression test of generated HTML, JSON and local links."""

import json
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from defusedxml.ElementTree import parse

root = Path("dist")
pages = list(root.rglob("*.html"))
assert pages and (root / "index.html").exists()
for file in pages:
    soup = BeautifulSoup(file.read_text(), "html.parser")
    assert soup.find("html", lang="ca") and soup.title, file
    assert len(soup.select("h1")) == 1, file
    for node in soup.select("a[href], img[src], link[href], script[src]"):
        path = node.get("href") or node["src"]
        if path.startswith("#"):
            assert soup.find(id=path[1:]), (file, path)
        elif path.startswith("/"):
            asset = root / urlsplit(path).path.lstrip("/")
            assert (asset / "index.html" if asset.is_dir() else asset).is_file(), (file, path)
        else:
            assert path.startswith("https://"), (file, path)
for file in root.glob("*/cerca.json"):
    for result in json.loads(file.read_text()):
        assert (root / result["url"].lstrip("/") / "index.html").exists()
for file in root.glob("*/rss.xml"):
    assert parse(file).find("./channel/item") is not None
print(f"{len(pages)} pàgines revisades")
