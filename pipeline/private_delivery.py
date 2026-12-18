"""Private monthly review. No SMTP account, recipient, or permission to publish by default."""

import argparse
import hashlib
import json
import os
import smtplib
import ssl
import sys
import tempfile
from contextlib import suppress
from datetime import date, datetime, timedelta
from email.errors import HeaderParseError
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, model_validator

from .store import config, town_dir

LIMIT = 16 * 1024 * 1024  # Leaves room for base64 on a 25 MB mail service.
STATUS = {"incomplete", "review_required"}


class ReviewError(ValueError):
    """Only these fixed, non-sensitive diagnostic messages are printed."""


def resolve_month(town, value="", today=None):
    timezone = ZoneInfo(config(town)["timezone"])
    value = value.strip()
    if not value:
        today = today or datetime.now(timezone).date()
        return (today.replace(day=1) - timedelta(days=1)).isoformat()[:7]
    try:
        if date.fromisoformat(value + "-01").isoformat()[:7] != value:
            raise ValueError
    except ValueError:
        raise ReviewError("Mes invàlid: indica AAAA-MM.") from None
    return value


def mail_config():
    if os.environ.get("REVIEW_POLICY_APPROVED") != "yes":
        raise ReviewError("Falta l’aprovació de la política de fonts i del lliurament privat.")
    names = ("HOST", "PORT", "USER", "PASSWORD", "FROM", "TO")
    data = {n: os.environ.get("REVIEW_SMTP_" + n, "") for n in names}
    if not all(data.values()):
        raise ReviewError("Falta configuració del correu privat.")
    try:
        port = int(data["PORT"])
        if not 1 <= port <= 65535:
            raise ValueError
        for key in ("FROM", "TO"):
            value = data[key]
            addr = Address(addr_spec=value)
            if not addr.domain or not addr.username or addr.addr_spec != value:
                raise ValueError
            # Require a single bare address, not a quoted list or display name.
            if any(c in value for c in "\r\n,;<>"):
                raise ValueError
    except (ValueError, HeaderParseError):
        raise ReviewError("Configuració de correu privat invàlida.") from None
    return data


def package(directory, town, month):
    directory = Path(directory)
    # Never recursively bundle a working directory: logs, model debug text and
    # credentials must not become attachments. Only a genuine successful writer
    # run bound to these exact bytes can be delivered.
    if directory.is_symlink() or (directory / "redaccio").is_symlink():
        raise ReviewError("El dossier no pot ser un enllaç simbòlic.")
    route = {}
    paths = {"evidence.json": directory / "evidence.json"}
    for name in ("edition.html", "edition.json", "writer-status.json"):
        paths[name] = directory / "redaccio" / name
    for name, path in paths.items():
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 100_000_000:
            raise ReviewError("Fitxers de revisió absents o invàlids.")
        route[name] = path.read_bytes()
    try:
        evidence = json.loads(route["evidence.json"])
        edition = json.loads(route["edition.json"])
        writer = json.loads(route["writer-status.json"])
        status = evidence["status"]
        if (evidence["town"], evidence["month"]) != (town, month) or status not in STATUS:
            raise ValueError
        if edition["status"] != "private_draft" or writer["status"] != "private_draft":
            raise ValueError
        for output, key in (
            ("evidence.json", "dossier_sha256"),
            ("edition.json", "edition_sha256"),
            ("edition.html", "html_sha256"),
        ):
            if writer[key] != hashlib.sha256(route[output]).hexdigest():
                raise ValueError
        if edition["dossier_sha256"] != writer["dossier_sha256"]:
            raise ValueError
        excluded = writer.get("excluded", {})
        if not isinstance(excluded, dict):
            raise TypeError
        if any(excluded.get(k) for k in ("privacy", "unapproved_source")):
            status = "incomplete"
    except (TypeError, KeyError, ValueError):
        raise ReviewError("Dossier o redacció incompatible, incomplet o modificat.") from None
    # Export NO raw dossier, technical preview, writer status, attached edition JSON or
    # pathname. Only the trusted writer's HTML and fixed metadata leave the runner.
    html = route["edition.html"]
    if len(html) > LIMIT:
        raise ReviewError("L’edició excedeix el límit d'enviament; no s'ha enviat.")
    manifest = (
        json.dumps(
            {
                "town": town,
                "month": month,
                "coverage": status,
                "status": "private_draft",
                "html_sha256": hashlib.sha256(html).hexdigest(),
                "dossier_sha256": hashlib.sha256(route["evidence.json"]).hexdigest(),
            },
            ensure_ascii=False,
            indent=2,
        ).encode()
        + b"\n"
    )
    return html, manifest, status


def send(town, month, html, status, *, manifest=None, context=None):
    cfg = mail_config()
    message = EmailMessage()
    message["From"] = cfg["FROM"]
    message["To"] = cfg["TO"]
    message["Date"] = formatdate(localtime=False)
    message["Subject"] = f"En clar · {town} · {month} · revisió privada"
    # Same logical issue across retries. SMTP cannot guarantee exactly-once delivery.
    domain = Address(addr_spec=cfg["FROM"]).domain
    message["Message-ID"] = f"<enclar.{town}.{month}.{status}@{domain}>"
    if html is None:
        message.set_content("No s’ha pogut preparar la proposta mensual. No s’ha publicat res.")
    else:
        note = (
            "La cobertura és incompleta."
            if status == "incomplete"
            else "La proposta requereix revisió editorial."
        )
        message.set_content(
            f"{note} Obre l’HTML adjunt per llegir el número i les cites. "
            "No s’ha publicat res. No el reenviïs com a número revisat."
        )
        message.add_attachment(
            html, maintype="text", subtype="html", filename=f"{town}-{month}.html"
        )
        message.add_attachment(
            manifest,
            maintype="application",
            subtype="json",
            filename=f"{town}-{month}-integritat.json",
        )
    # Implicit TLS only. No fallback to unauthenticated/plaintext transport.
    with smtplib.SMTP_SSL(
        cfg["HOST"], int(cfg["PORT"]), timeout=35, context=context or ssl.create_default_context()
    ) as server:
        server.login(cfg["USER"], cfg["PASSWORD"])
        server.send_message(message, from_addr=cfg["FROM"], to_addrs=[cfg["TO"]])


def _unique_pairs(pairs):
    item = {}
    for key, value in pairs:
        if key in item:
            raise ValueError("JSON object key repeated")
        item[key] = value
    return item


class _PublicRecord(BaseModel):
    # Astro strips unknown properties; reject them here rather than copying private data.
    model_config = ConfigDict(extra="forbid", strict=True)


_Nonempty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
_Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]
_Pdf = Annotated[str, StringConstraints(pattern=r"^/pdf/[a-zA-Z0-9_-]+\.pdf$")]


class _PublicSource(_PublicRecord):
    label: _Nonempty
    url: HttpUrl

    @model_validator(mode="after")
    def https_only(self):
        if self.url.scheme != "https" or self.url.username or self.url.password:
            raise ValueError("HTTPS source required")
        return self


class _PublicArticle(_PublicRecord):
    slug: _Slug
    title: _Nonempty
    topic: _Nonempty
    section: _Nonempty
    summary: _Nonempty
    paragraphs: list[_Nonempty] = Field(min_length=1)
    follow: _Nonempty
    sources: list[_PublicSource] = Field(min_length=1)
    art: Literal["vila", "parc", "escola", "diners"] | None
    image: HttpUrl | None = None
    imageAlt: str | None = None
    imageCredit: str | None = None

    @model_validator(mode="after")
    def image_credit_required(self):
        if self.image and (
            self.image.scheme != "https"
            or self.image.username
            or self.image.password
            or not (self.imageCredit or "").strip()
        ):
            raise ValueError("HTTPS image and credit required")
        return self


class _PublicEdition(_PublicRecord):
    date: Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
    number: _Nonempty
    title: _Nonempty
    pilot: bool
    pdf: _Pdf | None
    articles: list[_PublicArticle] = Field(min_length=1)

    @model_validator(mode="after")
    def logical_dates_and_ids(self):
        date.fromisoformat(self.date)
        slugs = {article.slug for article in self.articles}
        if len(slugs) != len(self.articles):
            raise ValueError("Repeated article slug")
        return self


def stage_reviewed(town, month, source, approved_digest):
    """Locally copy only the exact human-approved bytes; never commit/push/deploy."""
    source = Path(source)
    raw = source.read_bytes()
    if hashlib.sha256(raw).hexdigest() != approved_digest:
        raise ReviewError("El resum SHA-256 no coincideix amb els bytes aprovats.")
    try:
        # Validate all bytes, including any earlier duplicate member before parser overwrite.
        exact = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
        item = _PublicEdition.model_validate(exact)
        if item.date[:7] != month or item.pilot or item.number == "00":
            raise ValueError("Public edition month and number required")
    except (ValueError, KeyError, TypeError):
        raise ReviewError("Cal un número públic revisat del mes, no un dossier privat.") from None
    target = town_dir(town) / "edicions" / f"{month}.json"
    temp = None
    try:
        # Keep unfinished bytes out of Astro's *.json input, on the same filesystem.
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=".approved-", suffix=".tmp", dir=target.parent, delete=False
        ) as out:
            temp = Path(out.name)
            if out.write(raw) != len(raw):
                raise OSError("No s'han escrit tots els bytes aprovats.")
            out.flush()
            os.fsync(out.fileno())
        # A hard link publishes the complete file atomically and never clobbers a
        # concurrently created edition, including the published pilot.
        os.link(temp, target)
    except FileExistsError:
        raise ReviewError("Ja existeix un número per a aquest mes; no se sobreescriu.") from None
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                # The private, ignored temp file is not an edition. A cleanup error
                # does not undo a successful link or supersede the original error.
                with suppress(OSError, ValueError):
                    print(
                        "Avís: no s’ha pogut eliminar un fitxer temporal privat.",
                        file=sys.stderr,
                        flush=True,
                    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-config")
    month = sub.add_parser("month")
    month.add_argument("town")
    month.add_argument("--month", default="")
    for name in ("prepare", "failure", "stage-reviewed"):
        p = sub.add_parser(name)
        p.add_argument("town")
        p.add_argument("month")
        if name == "prepare":
            p.add_argument("directory", type=Path)
            p.add_argument("--send", action="store_true", help="Envia al revisor privat configurat")
        if name == "stage-reviewed":
            p.add_argument("source", type=Path)
            p.add_argument("--approved-sha256", required=True)
    a = parser.parse_args()
    try:
        if a.cmd == "check-config":
            mail_config()
            return 0
        target = resolve_month(a.town, a.month)
        if a.cmd == "month":
            print(target)
        elif a.cmd == "stage-reviewed":
            stage_reviewed(a.town, target, a.source, a.approved_sha256)
            print("Número revisat preparat localment, sense publicar.")
        elif a.cmd == "failure":
            send(a.town, target, None, "failed")
            print("Avís privat acceptat pel servidor de correu.")
        else:
            html, manifest, status = package(a.directory, a.town, target)
            if a.send:
                send(a.town, target, html, status, manifest=manifest)
            print("Estat editorial:", status)
            print("SMTP: missatge acceptat." if a.send else "Prova sense enviament.")
        return 0
    except ReviewError as exc:
        print(str(exc), file=sys.stderr)
    except (OSError, ValueError, KeyError, smtplib.SMTPException):
        # Even an SMTP error may contain a private address or a provider response.
        print("No s'ha pogut completar l'operació privada. No es publica res.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
