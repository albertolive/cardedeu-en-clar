"""Generate private review queues, AI notes, monthly edition PR drafts and email HTML."""

from __future__ import annotations

import calendar
import json
import re
from datetime import UTC, date, datetime
from html import escape
from pathlib import Path
from urllib.parse import urldefrag, urlsplit
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from .collect import is_reusable_image
from .evidence import private_write
from .llm import DEFAULT_CHAIN, LLMQuotaExceeded, complete_json, extract_json_model
from .store import VAR, config, town_dir
from .taxonomy import SECTIONS, classify, clean_title, is_public, norm

MODEL = DEFAULT_CHAIN[0][1]
DAILY_MAX = 8
ENRICH_MAX_ATTEMPTS = 3
MAX_MONTHLY_DOCS = 30
MAX_MONTHLY_EXCERPT = 1400


class Note(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=2, max_length=150)
    summary: str = Field(min_length=5, max_length=1100)
    evidence: str = Field(min_length=10, max_length=500)
    verify: str = Field(min_length=2, max_length=500)
    section: str | None = None
    topic: str | None = None


class DraftSource(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    label: str = Field(min_length=2, max_length=180)
    url: str = Field(min_length=12, max_length=500)


class DraftArticle(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    slug: str = Field(min_length=2, max_length=80)
    section: str = Field(min_length=2, max_length=40)
    topic: str = Field(min_length=2, max_length=80)
    title: str = Field(min_length=4, max_length=160)
    summary: str = Field(min_length=10, max_length=340)
    paragraphs: list[str] = Field(min_length=1, max_length=6)
    follow: str = Field(min_length=8, max_length=320)
    sources: list[DraftSource] = Field(min_length=1, max_length=8)


class DraftEdition(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=4, max_length=100)
    articles: list[DraftArticle] = Field(min_length=1, max_length=6)


def _trim_text(value: str, limit: int) -> str:
    clean_val = " ".join(value.split())
    if len(clean_val) <= limit:
        return clean_val
    cut = clean_val[: limit - 1].rsplit(" ", 1)[0].rstrip(".,;:·- ")
    return (cut or clean_val[: limit - 1]) + "…"


def parse_note(raw: str | None) -> Note | None:
    return Note.model_validate_json(raw) if raw else None


def resolve_section(routed: dict[str, str | bool | None], note: Note | None) -> str:
    if note and note.section in SECTIONS:
        return note.section
    return str(routed["section"])


def parse_ai_payload(payload):
    return extract_json_model(payload, Note)


def infer(row, *, before_call=None):
    instructions = Path(__file__).with_name("prompt.txt").read_text()
    user_content = json.dumps(
        {"title": row["title"], "document": row["excerpt"]}, ensure_ascii=False
    )
    return complete_json(
        instructions,
        user_content,
        Note,
        max_tokens=1000,
        temperature=0.1,
        before_call=before_call,
        max_attempts=ENRICH_MAX_ATTEMPTS,
    )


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
    day = now.date().isoformat()
    for row in rows:
        if row["digest"] in done or row["digest"] in rejected:
            continue
        if not is_public(row["title"]) or not is_public(row["excerpt"]):
            continue
        if provider is not infer and not reserve(db, day):
            break
        try:
            outcome = (
                provider(row, before_call=lambda: reserve(db, day))
                if provider is infer
                else provider(row)
            )
            if isinstance(outcome, Note):
                note, used_model = outcome, MODEL
            else:
                note, used_model = outcome.data, f"{outcome.provider}/{outcome.model}"
            if note.evidence not in row["excerpt"]:
                raise ValueError("Cita inexacta")
            if note.section and note.section not in SECTIONS:
                note.section = None
        except LLMQuotaExceeded:
            break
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
            used_model,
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
    known, _ = history(town)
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
            approved_topic=last[1] if last else None,
        )
        tag = "Seguiment de " + last[1] + " (" + last[0] + ")" if last else routed["section"]
        if last and r["revision"] == 1 and r["published"] and r["published"] <= last[0]:
            tag = "Antecedent ja citat · " + last[1]
        note = parse_note(r["summary"])
        section = resolve_section(routed, note)
        topic = routed["topic"] or "Per classificar"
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


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", norm(value)).strip("-")
    return slug or "article"


def _next_issue_number(town: str) -> str:
    nums = []
    for file in (town_dir(town) / "edicions").glob("*.json"):
        raw = str(json.loads(file.read_text()).get("number", "")).strip()
        if raw.isdigit():
            nums.append(int(raw))
    return f"{(max(nums) + 1) if nums else 1:02d}"


def _edition_date(month: str, today: date) -> str:
    year, mon = (int(part) for part in month.split("-"))
    last_day = date(year, mon, calendar.monthrange(year, mon)[1])
    return min(last_day, today).isoformat()


def _source_priority(row) -> tuple[int, int]:
    src = row.get("source") or "Ajuntament"
    if src == "BOPB":
        weight = 0
    elif row.get("expires"):
        weight = 1
    elif src == "e-Tauler":
        weight = 2
    elif row.get("kind") == "noticia":
        weight = 3
    else:
        weight = 4
    stamp = row.get("published") or (row.get("seen") or "")[:10]
    date_num = int(stamp.replace("-", "")) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", stamp) else 0
    return (weight, -date_num)


def compose_edition(db, town: str, month: str, *, caller=None, force: bool = False, now=None):
    if not re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", month):
        raise ValueError(f"Mes invàlid: {month}")
    # Legacy test-only composer. No ad-hoc invocation may bypass the reviewed writer.
    if caller is None:
        raise RuntimeError("Usa el flux privat pipeline.evidence i pipeline.evidence_writer")
    private_root = VAR.resolve() / "private"
    folder = (private_root / town_dir(town).name / "legacy").resolve()
    if not folder.is_relative_to(private_root):
        raise ValueError("El dossier de prova ha de quedar dins de var/private")
    target = folder / f"{month}.json"
    if target.exists() and not force:
        raise FileExistsError(f"L'edició {month} ja existeix: {target}")

    cfg = config(town)
    tz = ZoneInfo(cfg["timezone"])
    now = now or datetime.now(UTC)
    today = now.astimezone(tz).date()
    first = datetime.strptime(month, "%Y-%m").replace(tzinfo=tz)
    after = first.replace(year=first.year + first.month // 12, month=first.month % 12 + 1)

    start_iso = first.astimezone(UTC).isoformat()
    end_iso = after.astimezone(UTC).isoformat()
    rows = db.execute(
        """SELECT v.url, v.title, v.published, v.seen, v.excerpt, v.digest, v.parent,
                  m.source, m.kind, m.category, m.expires,
                  md.image AS media_image, md.alt AS media_alt
           FROM versions v
           LEFT JOIN metadata m ON m.town=v.town AND m.url=v.url
           LEFT JOIN media md ON md.town=v.town AND md.url=v.url
           WHERE v.town=?
             AND v.parent IS NULL
             AND v.seen>=? AND v.seen<?
             AND NOT EXISTS (
               SELECT 1 FROM versions n
               WHERE n.town=v.town AND n.url=v.url
                 AND n.seen>=? AND n.seen<?
                 AND n.revision>v.revision
             )
           ORDER BY coalesce(v.published, substr(v.seen, 1, 10)) DESC, v.url ASC""",
        town,
        start_iso,
        end_iso,
        start_iso,
        end_iso,
    )

    known, existing_topics = history(town)
    corrections = {
        entry["url"]: entry
        for entry in cfg.get("corrections", [])
        if isinstance(entry, dict) and entry.get("url")
    }

    public_docs = []
    seen_urls: set[str] = set()
    seen_digests: set[str] = set()
    for r in rows:
        url = r["url"]
        if url in seen_urls or r["digest"] in seen_digests:
            continue
        if r["kind"] not in ("noticia", "edicte", "anunci", "pagina"):
            continue
        title = clean_title(r["title"])
        excerpt = r["excerpt"] or ""
        known_match = known.get(url)
        routed = classify(
            title,
            excerpt,
            category=r["category"],
            approved_topic=known_match[1] if known_match else None,
        )
        if not routed["public"] or not is_public(title) or not is_public(excerpt):
            continue
        seen_urls.add(url)
        seen_digests.add(r["digest"])
        corr = corrections.get(url)
        display_title = clean_title(corr["title"]) if corr and corr.get("title") else title
        raw_img = r.get("media_image")
        raw_alt = r.get("media_alt")
        image = is_reusable_image(raw_img, raw_alt, url) if raw_img else None
        public_docs.append(
            {
                "url": url,
                "title": display_title,
                "source": r["source"] or "Ajuntament",
                "kind": r["kind"],
                "published": r["published"] or (r["seen"] or "")[:10],
                "expires": r["expires"],
                "section": str(routed["section"]),
                "topic": routed["topic"],
                "note": corr.get("note") if corr else None,
                "excerpt": excerpt[:MAX_MONTHLY_EXCERPT],
                "image": image,
                "imageAlt": raw_alt.strip()[:220]
                if image and raw_alt and raw_alt.strip()
                else None,
            }
        )

    if not public_docs:
        raise ValueError(f"No hi ha documents oficials públics per al mes {month}")

    selected = sorted(public_docs, key=_source_priority)[:MAX_MONTHLY_DOCS]

    by_url = {d["url"]: d for d in selected}
    prompt_docs = [
        {k: v for k, v in d.items() if k not in ("image", "imageAlt") and v is not None}
        for d in selected
    ]
    user_payload = json.dumps(
        {
            "town": cfg["name"],
            "month": month,
            "allowed_sections": list(SECTIONS),
            "existing_topics": list(existing_topics),
            "documents": prompt_docs,
        },
        ensure_ascii=False,
    )
    instructions = Path(__file__).with_name("prompt_monthly.txt").read_text()
    outcome = complete_json(
        instructions,
        user_payload,
        DraftEdition,
        max_tokens=4500,
        temperature=0.15,
        timeout=120.0,
        caller=caller,
    )
    draft: DraftEdition = outcome.data

    existing_topic_by_slug = {_slugify(t): t for t in existing_topics}
    used_slugs: set[str] = set()
    articles = []
    for art in draft.articles[:6]:
        verified_sources = []
        seen_src_urls: set[str] = set()
        for src in art.sources:
            clean_url = urldefrag(src.url).url
            if clean_url in by_url and clean_url not in seen_src_urls:
                label = src.label.strip() or by_url[clean_url]["title"]
                if not is_public(label):
                    label = by_url[clean_url]["title"]
                if not is_public(label):
                    continue
                seen_src_urls.add(clean_url)
                verified_sources.append({"label": _trim_text(label, 180), "url": clean_url})
        if not verified_sources:
            continue

        paragraphs = [p.strip() for p in art.paragraphs if p.strip() and is_public(p)]
        if (
            not paragraphs
            or not is_public(art.title)
            or not is_public(art.summary)
            or not is_public(art.follow)
            or not is_public(art.topic)
        ):
            continue

        safe_slug_src = (
            art.slug if art.slug and is_public(art.slug.replace("-", " ")) else art.title
        )
        slug = _slugify(safe_slug_src)[:60].rstrip("-") or "article"
        base_slug = slug
        suffix = 2
        while slug in used_slugs:
            slug = f"{base_slug}-{suffix}"
            suffix += 1
        used_slugs.add(slug)

        section = (
            art.section
            if art.section in SECTIONS
            else by_url[verified_sources[0]["url"]]["section"]
        )
        topic_slug = _slugify(art.topic)
        topic = existing_topic_by_slug.setdefault(topic_slug, art.topic.strip())

        photo_doc = next(
            (by_url[s["url"]] for s in verified_sources if by_url[s["url"]]["image"]), None
        )
        entry = {
            "slug": slug,
            "section": section,
            "topic": topic,
            "title": _trim_text(art.title, 110),
            "summary": _trim_text(art.summary, 260),
            "paragraphs": paragraphs,
            "follow": art.follow.strip(),
            "sources": verified_sources,
            "art": None,
        }
        if photo_doc:
            entry["image"] = photo_doc["image"]
            entry["imageAlt"] = photo_doc["imageAlt"] or entry["title"]
            entry["imageCredit"] = (
                f"Ajuntament de {cfg['name']}"
                if photo_doc["source"] == "Ajuntament"
                else photo_doc["source"]
            )
        articles.append(entry)

    if not articles:
        raise ValueError(
            "Cap article generat no ha superat la verificació de fonts oficials i privadesa."
        )

    issue_title = (
        _trim_text(draft.title, 70) if is_public(draft.title) else f"Resum mensual · {month}"
    )
    existing_number = None
    if force and target.exists():
        raw_num = str(json.loads(target.read_text()).get("number", "")).strip()
        if raw_num:
            existing_number = raw_num
    edition = {
        "date": _edition_date(month, today),
        "number": existing_number or _next_issue_number(town),
        "title": issue_title,
        "pilot": False,
        "pdf": None,
        "articles": articles,
    }
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    folder.chmod(0o700)
    private_write(target, json.dumps(edition, ensure_ascii=False, indent=2) + "\n")

    errors = db.execute("SELECT url, error FROM checks WHERE town=? AND error IS NOT NULL", town)
    pr_lines = [
        f"## Edició mensual automàtica · {cfg['name']} ({month} · Núm. {edition['number']})",
        "",
        f"- **Model utilitzat:** `{outcome.provider}/{outcome.model}`",
        f"- **Documents oficials analitzats:** {len(selected)} (d'un total de {len(public_docs)} públics del mes)",
        f"- **Articles generats i verificats:** {len(articles)} (totes les URLs comprovades contra Cloudflare D1)",
    ]
    if outcome.tried:
        pr_lines.append(
            f"- **Fallbacks activats abans del model guanyador:** {', '.join(outcome.tried)}"
        )
    if errors:
        pr_lines.append(f"- **Incidències de recollida pendents:** {len(errors)} URL(s) amb error")
    pr_lines.extend(["", "### Articles inclosos"])
    for a in articles:
        src_links = ", ".join(f"[{s['label']}]({s['url']})" for s in a["sources"])
        pr_lines.append(f"- **{a['title']}** (*{a['section']} · {a['topic']}*) — {src_links}")
    pr_lines.extend(["", "### Revisió ràpida abans de clicar Merge"])
    pr_lines.append(
        "- [ ] Comprova dates, imports i estat dels tràmits (inicial vs definitiu) amb les fonts oficials."
    )
    for m in cfg.get("manual", []):
        pr_lines.append(f"- [ ] Font manual sense RSS: [{m['label']}]({m['url']})")
    pr_md = "\n".join(pr_lines) + "\n"
    private_write(target.with_suffix(".pr.md"), pr_md)
    return edition, outcome, target


def write(town, filename, content):
    folder = VAR / town
    folder.mkdir(exist_ok=True, parents=True)
    file = folder / filename
    file.write_text(content)
    print(file)
