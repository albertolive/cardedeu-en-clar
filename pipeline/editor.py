"""Generate private review queues, optional AI notes and the approved email HTML."""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from urllib.parse import urldefrag, urlsplit
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, ConfigDict, Field

from .store import VAR, config, town_dir
from .taxonomy import SECTIONS, classify, clean_title

MODEL = "@cf/qwen/qwen3-30b-a3b-fp8"
DAILY_MAX = 8


class Note(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=2, max_length=150)
    summary: str = Field(min_length=5, max_length=1100)
    evidence: str = Field(min_length=10, max_length=500)
    verify: str = Field(min_length=2, max_length=500)
    section: str | None = None
    topic: str | None = None


def parse_note(raw: str | None) -> Note | None:
    return Note.model_validate_json(raw) if raw else None


def resolve_section(routed: dict[str, str | bool | None], note: Note | None) -> str:
    if note and note.section in SECTIONS:
        return note.section
    return str(routed["section"])


def parse_ai_payload(payload):
    result = payload.get("result", payload) if isinstance(payload, dict) else payload
    raw = None
    if isinstance(result, dict):
        choices = result.get("choices")
        if isinstance(choices, list) and choices:
            msg = choices[0].get("message") or {}
            raw = msg.get("content")
        elif "response" in result:
            raw = result["response"]
        else:
            raw = result
    else:
        raw = result
    if isinstance(raw, str):
        cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()
        return Note.model_validate_json(cleaned)
    return Note.model_validate(raw)


def infer(row):
    account = os.environ["CF_ACCOUNT_ID"]
    instructions = Path(__file__).with_name("prompt.txt").read_text()
    response = httpx.post(
        f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{MODEL}",
        headers={"Authorization": "Bearer " + os.environ["AI_TOKEN"]},
        timeout=60,
        json={
            "messages": [
                {"role": "system", "content": instructions},
                {
                    "role": "user",
                    "content": json.dumps(
                        {"title": row["title"], "document": row["excerpt"]}, ensure_ascii=False
                    ),
                },
            ],
            "max_tokens": 1000,
            "temperature": 0.1,
            "response_format": {"type": "json_schema", "json_schema": Note.model_json_schema()},
        },
    )
    response.raise_for_status()
    return parse_ai_payload(response.json())


def reserve(db, day):
    return bool(
        db.execute(
            """INSERT INTO quota(day,attempts) VALUES(?,1)
      ON CONFLICT(day) DO UPDATE SET attempts=attempts+1 WHERE attempts<? RETURNING attempts""",
            day,
            DAILY_MAX,
        )
    )


def enrich(db, town, provider=infer):
    now = datetime.now(UTC)
    rows = db.execute(
        """SELECT v.* FROM versions v LEFT JOIN summaries s
      ON v.town=s.town AND v.digest=s.digest WHERE v.town=? AND s.digest IS NULL
      AND NOT EXISTS (SELECT 1 FROM rejected_notes r WHERE r.town=v.town AND r.digest=v.digest)
      AND NOT EXISTS (SELECT 1 FROM versions n WHERE n.town=v.town AND n.url=v.url AND n.revision>v.revision)
      ORDER BY v.seen DESC, v.url LIMIT 50""",
        town,
    )
    done = set()
    rejected = set()
    for row in rows:
        if row["digest"] in done or row["digest"] in rejected:
            continue
        if not reserve(db, now.date().isoformat()):
            break
        try:
            note = provider(row)
            if note.evidence not in row["excerpt"]:
                raise ValueError("Cita inexacta")
            if note.section and note.section not in SECTIONS:
                note.section = None
        except ValueError:
            db.execute(
                "INSERT OR IGNORE INTO rejected_notes VALUES(?,?,?)",
                town,
                row["digest"],
                "Format o cita no verificats",
            )
            rejected.add(row["digest"])
            continue
        db.execute(
            "INSERT INTO summaries VALUES(?,?,?,?,?)",
            town,
            row["digest"],
            MODEL,
            now.isoformat(),
            note.model_dump_json(),
        )
        done.add(row["digest"])
    if rejected:
        raise ValueError(f"{len(rejected)} notes en quarantena per format o cita inexacta")
    return len(done)


def history(town):
    known = {}
    topics = set()
    for file in sorted((town_dir(town) / "edicions").glob("*.json")):
        issue = json.loads(file.read_text())
        issue_urls = {}
        for article in issue["articles"]:
            topics.add(article["topic"])
            for src in article["sources"]:
                issue_urls.setdefault(urldefrag(src["url"]).url, (issue["date"], article["topic"]))
        known.update(issue_urls)
    return known, tuple(sorted(topics))


def report(db, town, month, candidates=None):
    cfg = config(town)
    tz = ZoneInfo(cfg["timezone"])
    first = datetime.strptime(month, "%Y-%m").replace(tzinfo=tz)
    after = first.replace(year=first.year + first.month // 12, month=first.month % 12 + 1)
    rows = db.execute(
        """SELECT v.*,s.summary,r.reason,m.source,m.kind,m.category,m.expires
    FROM versions v
    LEFT JOIN rejected_notes r ON r.town=v.town AND r.digest=v.digest
    LEFT JOIN summaries s ON s.town=v.town AND s.digest=v.digest
    LEFT JOIN metadata m ON m.town=v.town AND m.url=v.url
    WHERE v.town=? AND v.seen>=? AND v.seen<?
    ORDER BY v.seen DESC,v.revision DESC,v.url""",
        town,
        first.astimezone(UTC).isoformat(),
        after.astimezone(UTC).isoformat(),
    )
    known, existing_topics = history(town)
    out = [
        f"# {cfg['name']} en clar · {month} · Revisió privada",
        "Canvis detectats durant el mes per data de lectura. La primera càrrega inclou antecedents. Verifica cada termini, import i votació amb els originals abans d’editar.",
    ]
    urls = set()
    hashes = set()
    for r in rows:
        if r["url"] in urls:
            continue
        urls.add(r["url"])
        if r["digest"] in hashes:
            continue
        hashes.add(r["digest"])
        last = known.get(r["url"]) or known.get(r["parent"])
        cleaned = clean_title(r["title"])
        routed = classify(
            cleaned,
            r["excerpt"],
            category=r["category"],
            existing_topics=existing_topics,
        )
        tag = "Seguiment de " + last[1] + " (" + last[0] + ")" if last else routed["section"]
        if last and r["revision"] == 1 and r["published"] and r["published"] <= last[0]:
            tag = "Antecedent ja citat · " + last[1]
        note = parse_note(r["summary"])
        section = resolve_section(routed, note)
        topic = (last[1] if last else None) or routed["topic"] or "Per classificar"
        # Hand off source-backed candidates only. A draft can never be built as an edition.
        if (
            candidates is not None
            and not tag.startswith("Antecedent")
            and routed["public"]
            and (note or r["kind"] in ("noticia", "edicte", "anunci"))
        ):
            candidates.append(
                {
                    "slug": "doc-" + r["digest"][:12],
                    "section": section,
                    "topic": topic,
                    "title": note.title if note else cleaned,
                    "summary": note.summary if note else "",
                    "paragraphs": [],
                    "follow": note.verify
                    if note
                    else "Verifica el document oficial abans de publicar.",
                    "sources": [{"label": cleaned, "url": r["url"]}],
                    "art": None,
                    "published": r["published"],
                    "expires": r["expires"],
                    "sourceKind": r["source"] or "Ajuntament",
                }
            )
        meta_bits = [
            tag,
            r["source"] or "Ajuntament",
            f"Versió {r['revision']}",
            f"Publicació {r['published'] or 'per confirmar'}",
        ]
        if r["expires"]:
            meta_bits.append(f"Termini fins al {r['expires']}")
        out.extend(
            [
                f"## {note.title if note else cleaned}",
                " · ".join(meta_bits),
                r["url"],
            ]
        )
        if r["parent"]:
            out.append("Annex de " + r["parent"])
        if r["chars"] > len(r["excerpt"]):
            out.append("Només extracte. Obre el document sencer.")
        if r["reason"]:
            out.append("Nota descartada: " + r["reason"])
        if note:
            out.extend(
                [
                    note.summary,
                    "Fragment: " + note.evidence,
                    "Pendent de contrastar: " + note.verify,
                ]
            )
        else:
            out.append("Extracte automàtic sense revisió: " + r["excerpt"][:450])
    out.append("## Incidències de la darrera lectura de cada URL")
    out.extend(
        f"{r['url']} · {r['error']}"
        for r in db.execute("SELECT url,error FROM checks WHERE town=? AND error IS NOT NULL", town)
    )
    out.append("## Revisió manual obligatòria per valorar la cobertura")
    out.extend(s["label"] + " · " + s["url"] for s in cfg["manual"])
    return "\n\n".join(out) + "\n"


def newsletter(town, month, site):
    parts = urlsplit(site)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or parts.username is not None
        or parts.password is not None
    ):
        raise ValueError("Cal una arrel HTTPS a SITE_URL")
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise ValueError(month)
    issue = json.loads((town_dir(town) / "edicions" / (month + ".json")).read_text())
    base = escape(site.rstrip("/") + "/" + town + "/")
    name = escape(config(town)["name"])
    content = [
        f'<div lang="ca" style="max-width:620px;margin:auto;color:#123b36;font:17px/1.6 Arial,sans-serif"><p>{name} en clar · Núm. {escape(issue["number"])}</p>',
        f'<h1 style="font-family:Georgia,serif">{escape(issue["title"])}</h1>',
        f'<p><a href="{base}terminis/">Consulta les dates clau actualitzades</a></p>',
    ]
    for a in issue["articles"]:
        url = base + "articles/" + month + "/" + escape(a["slug"]) + "/"
        content.append(
            f'<h2 style="font: bold 23px Georgia,serif"><a style="color:#123b36" href="{url}">{escape(a["title"])}</a></h2><p>{escape(a["summary"])}</p>'
        )
    content.append(
        f'<p><a href="{base}edicions/{month}/">Llegeix el número complet i consulta les fonts</a></p></div>'
    )
    return "\n".join(content)


def write(town, filename, content):
    folder = VAR / town
    folder.mkdir(exist_ok=True, parents=True)
    file = folder / filename
    file.write_text(content)
    print(file)
