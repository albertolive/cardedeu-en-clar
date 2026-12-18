"""Generate a temporary second fixture during CI to prove routing isolation."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from bs4 import BeautifulSoup

with TemporaryDirectory(prefix="vila-", dir="municipis") as fixture:
    tmp = Path(fixture)
    # TemporaryDirectory may use underscores. Use a valid municipality slug.
    import hashlib

    temp = tmp.parent / (
        "test-" + hashlib.md5(tmp.name.encode(), usedforsecurity=False).hexdigest()[:10]
    )
    tmp.rename(temp)
    try:
        (temp / "edicions").mkdir()
        (temp / "municipi.json").write_text(
            json.dumps(
                {
                    "name": "Vila de prova",
                    "region": "Prova",
                    "timezone": "Europe/Madrid",
                    "manual": [],
                    "feeds": [],
                    "newsletter": "https://example.org/newsletter",
                }
            )
        )
        (temp / "terminis.json").write_text("[]")
        for n in ("01", "02"):
            article = {
                "title": "Text " + n,
                "slug": "tema",
                "summary": "Exemple",
                "paragraphs": ["Primer paràgraf"],
                "sources": [{"label": "Test", "url": "https://example.org"}],
                "topic": "Prova",
                "section": "Prova",
                "follow": "Pendent",
                "art": None,
            }
            (temp / "edicions" / ("2026-" + n + ".json")).write_text(
                json.dumps(
                    {
                        "date": f"2026-{n}-01",
                        "number": n,
                        "title": "Número " + n,
                        "pilot": True,
                        "pdf": None,
                        "articles": [article],
                    }
                )
            )
        # Independent evidence is optional. Only render the kind that was verified.
        decision = {"url": "https://example.org#page=1", "label": "Resolució", "date": "2026-01-01"}
        debate = {"url": "https://example.org/video?t=10", "label": "Vídeo", "date": "2026-02-01"}
        (temp / "fonts-del-ple.json").write_text(
            json.dumps(
                {
                    "2026-01/tema": {"expedient": "Prova A", "decision": decision},
                    "2026-02/tema": {"expedient": "Prova B", "debate": debate},
                }
            )
        )
        site_env = {**os.environ, "SITE_URL": "https://EXAMPLE.INVALID:443"}
        with TemporaryDirectory(prefix=".ignored-review-", dir="municipis") as hidden:
            (Path(hidden) / "municipi.json").write_text("intentionally not a municipality")
            subprocess.run(["npm", "run", "build"], check=True, env=site_env)
            validator = [sys.executable, "scripts/check_site.py"]
            subprocess.run(validator, check=True, env=site_env)
            front = Path("dist") / temp.name / "index.html"
            complete = front.read_text()
            canonical = re.search(r'<link rel="canonical"[^>]*>', complete)
            assert canonical, "El build configurat ha de generar la canònica de la vila"
            try:
                for replacement, message in (
                    ("", "cal una única URL canònica"),
                    (canonical[0] * 2, "cal una única URL canònica"),
                    (
                        canonical[0].replace("//example.invalid", "//other.invalid"),
                        "origen canònic diferent de SITE_URL",
                    ),
                    (
                        canonical[0].replace("//example.invalid", "//example.invalid:444"),
                        "origen canònic diferent de SITE_URL",
                    ),
                ):
                    assert replacement != canonical[0], replacement
                    front.write_text(
                        complete[: canonical.start()] + replacement + complete[canonical.end() :]
                    )
                    result = subprocess.run(
                        validator, check=False, env=site_env, capture_output=True, text=True
                    )
                    assert result.returncode and message in result.stderr, result.stderr
            finally:
                front.write_text(complete)
        data = Path("dist") / temp.name
        assert "Text 02" in (data / "index.html").read_text()
        assert "Text 01" in (data / "temes/prova/index.html").read_text()
        assert "Cardedeu" not in (data / "cerca.json").read_text()
        assert "Text 02" not in (Path("dist") / "cardedeu/cerca.json").read_text()
        for route, expected, label in (
            ("edicions/2026-01", decision, "Què es va acordar"),
            ("articles/2026-01/tema", decision, "Què es va acordar"),
            ("", debate, "Què s’hi va dir"),
            ("edicions/2026-02", debate, "Què s’hi va dir"),
        ):
            page = BeautifulSoup((data / route / "index.html").read_text(), "html.parser")
            [link] = page.select("article [data-plenary] a")
            assert (link["href"], link.b.get_text(), link.time["datetime"]) == (
                expected["url"],
                label,
                expected["date"],
            )
            other = page.select("article .sources:not([data-plenary]) a")
            assert [a["href"] for a in other] == (
                [] if expected == decision else ["https://example.org"]
            )
        print("Prova de dos municipis correcta. Torna a compilar per servir només dades reals.")
    finally:
        temp.rename(tmp)
