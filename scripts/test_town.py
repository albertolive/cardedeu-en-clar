"""Generate a temporary second fixture during CI to prove routing isolation."""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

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
        subprocess.run(
            ["npm", "run", "build"],
            check=True,
            env={**os.environ, "SITE_URL": "https://example.invalid"},
        )
        subprocess.run([sys.executable, "scripts/check_site.py"], check=True)
        data = Path("dist") / temp.name
        assert "Text 02" in (data / "index.html").read_text()
        assert "Text 01" in (data / "temes/prova/index.html").read_text()
        assert "Cardedeu" not in (data / "cerca.json").read_text()
        assert "Text 02" not in (Path("dist") / "cardedeu/cerca.json").read_text()
        print("Prova de dos municipis correcta. Torna a compilar per servir només dades reals.")
    finally:
        temp.rename(tmp)
