"""Publish strictly public, classified official activity to municipis/<town>/novetats.json."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, field_validator, model_validator

from .collect import is_reusable_image
from .editor import history, parse_note, resolve_section
from .store import config, town_dir
from .taxonomy import SECTIONS, SOURCES, classify, clean_title, is_public, norm

MAX_ITEMS = 45
LOOKBACK_DAYS = 60


def _valid_iso_date(value: str | None) -> str | None:
    if not value or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None


class NovetatItem(BaseModel):
    id: str = Field(min_length=8, max_length=32)
    title: str = Field(min_length=3, max_length=220)
    source: Literal["Ajuntament", "e-Tauler", "BOPB", "DOGC"]
    sourceUrl: str = Field(min_length=12, max_length=500)
    section: str = Field(min_length=2, max_length=40)
    topic: str | None = Field(default=None, max_length=80)
    published: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    expires: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    kind: Literal["noticia", "edicte", "anunci"]
    note: str | None = Field(default=None, max_length=320)
    image: str | None = Field(default=None, max_length=500)
    imageAlt: str | None = Field(default=None, max_length=220)

    @field_validator("published", "expires")
    @classmethod
    def check_calendar_date(cls, value: str | None) -> str | None:
        if value is not None:
            date.fromisoformat(value)
        return value

    @field_validator("sourceUrl", "image")
    @classmethod
    def check_https(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value)
        if parts.scheme != "https" or not parts.hostname or parts.username:
            raise ValueError("URL no segura")
        return value

    @field_validator("section")
    @classmethod
    def check_section(cls, value: str) -> str:
        if value not in SECTIONS:
            raise ValueError(f"Secció desconeguda: {value}")
        return value

    @field_validator("note", "imageAlt", mode="before")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        if isinstance(value, str):
            value = value.strip()
            return value or None
        return value

    @model_validator(mode="after")
    def clear_orphan_image_alt(self) -> NovetatItem:
        if not self.image:
            self.imageAlt = None
        return self


class NovetatsFeed(BaseModel):
    updated: str
    items: list[NovetatItem]


def _factual_note(row, expires: str | None) -> str | None:
    bits = []
    category = (row["category"] or "").strip()
    if category:
        bits.append(f"Matèria: {category}.")
    if expires:
        y, m, d = expires.split("-")
        bits.append(f"Exposició pública oficial fins al {int(d)}/{int(m)}/{y}.")
    elif row["source"] == "BOPB":
        bits.append("Publicació oficial al Butlletí Oficial de la Província de Barcelona.")
    text = " ".join(bits) if bits else None
    return text if text and is_public(text) else None


def _fit_text(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return (cut or text[: limit - 1]) + "…"


def build_novetats(db, town, *, now=None) -> list[dict]:
    cfg = config(town)
    tz = ZoneInfo(cfg["timezone"])
    now = now or datetime.now(UTC)
    today = now.astimezone(tz).date().isoformat()
    cutoff = (now.astimezone(tz).date() - timedelta(days=LOOKBACK_DAYS)).isoformat()
    known, existing_topics = history(town)
    corrections = {
        entry["url"]: entry
        for entry in cfg.get("corrections", [])
        if isinstance(entry, dict) and entry.get("url")
    }

    rows = db.execute(
        """SELECT v.url, v.title, v.published, v.seen, v.excerpt, v.parent, v.digest,
                  m.source, m.kind, m.category, m.expires, s.summary,
                  md.image AS media_image, md.alt AS media_alt
           FROM versions v
           LEFT JOIN metadata m ON m.town=v.town AND m.url=v.url
           LEFT JOIN summaries s ON s.town=v.town AND s.digest=v.digest
           LEFT JOIN media md ON md.town=v.town AND md.url=v.url
           WHERE v.town=?
             AND v.parent IS NULL
             AND NOT EXISTS (
               SELECT 1 FROM versions n
               WHERE n.town=v.town AND n.url=v.url AND n.revision>v.revision
             )
           ORDER BY coalesce(v.published, substr(v.seen, 1, 10)) DESC, v.url ASC""",
        town,
    )

    items: list[NovetatItem] = []
    seen_urls: set[str] = set()
    seen_keys: set[tuple[str, str, str]] = set()

    for r in rows:
        url = r["url"]
        if url in seen_urls:
            continue
        kind = r["kind"]
        if kind not in ("noticia", "edicte", "anunci"):
            continue
        source = r["source"] if r["source"] in SOURCES else "Ajuntament"
        published = _valid_iso_date(r["published"]) or _valid_iso_date(
            r["seen"][:10] if r["seen"] else None
        )
        if not published:
            continue
        expires = _valid_iso_date(r["expires"])
        if published < cutoff and not (expires and expires >= today):
            continue

        title = clean_title(r["title"])
        routed = classify(
            title,
            r["excerpt"] or "",
            category=r["category"],
            existing_topics=existing_topics,
        )
        if not routed["public"]:
            continue

        corr = corrections.get(url)
        display_title = clean_title(corr["title"]) if corr and corr.get("title") else title
        if not is_public(display_title):
            continue

        dedupe_key = (source, published, norm(title)[:80])
        if dedupe_key in seen_keys:
            continue
        seen_urls.add(url)
        seen_keys.add(dedupe_key)

        note_obj = parse_note(r["summary"])
        section = resolve_section(routed, note_obj)
        known_match = known.get(url)
        topic = (known_match[1] if known_match else None) or routed["topic"]
        note = _factual_note(r, expires)
        if corr and corr.get("note"):
            corr_note = _fit_text(corr["note"].strip(), 320)
            if corr_note and is_public(corr_note):
                note = corr_note

        raw_img = r.get("media_image")
        raw_alt = r.get("media_alt")
        image = is_reusable_image(raw_img, raw_alt, url) if raw_img else None
        image_alt = _fit_text(raw_alt.strip(), 220) if image and raw_alt and raw_alt.strip() else None

        items.append(
            NovetatItem(
                id=sha256(url.encode()).hexdigest()[:16],
                title=_fit_text(display_title, 220),
                source=source,
                sourceUrl=url,
                section=section,
                topic=topic,
                published=published,
                expires=expires,
                kind=kind,
                note=note,
                image=image,
                imageAlt=image_alt,
            )
        )

    items.sort(key=lambda it: (it.published, it.source, it.title, it.id), reverse=True)
    active = [it for it in items if it.expires and it.expires >= today]
    recent = [it for it in items if not (it.expires and it.expires >= today)][:MAX_ITEMS]
    kept = active + recent
    kept.sort(key=lambda it: (it.published, it.source, it.title, it.id), reverse=True)
    return [it.model_dump() for it in kept]


def publish(db, town, *, now=None) -> tuple[bool, int]:
    now = now or datetime.now(UTC)
    target = town_dir(town) / "novetats.json"
    items = build_novetats(db, town, now=now)

    existing_items = None
    existing_updated = None
    if target.exists():
        old = json.loads(target.read_text())
        existing_items = old.get("items")
        existing_updated = old.get("updated")

    if existing_items == items and existing_updated:
        return False, len(items)

    feed = NovetatsFeed(updated=now.replace(microsecond=0).isoformat(), items=items)
    target.write_text(json.dumps(feed.model_dump(), ensure_ascii=False, indent=2) + "\n")
    return True, len(items)
