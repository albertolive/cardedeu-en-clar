"""Paired, private evidence experiment. No network, publication, or model calls."""

import argparse
import hashlib
import json
import secrets
from collections import Counter
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from .evidence import private_write

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Id = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,48}$")]
Measure = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Kind = Literal["decision", "context", "unknown"]
ARMS = ("documents", "plus")


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Setting(Model):
    place: Text
    timezone: Text  # source jurisdiction, not the computer clock
    language: Text


class Window(Model):
    start_s: Measure
    end_s: Measure
    turn_id: Id | None = None  # optional official index marker; never inferred from a voice

    @model_validator(mode="after")
    def ordered(self):
        if self.end_s <= self.start_s:
            raise ValueError("empty or reversed media interval")
        return self


class Source(Model):
    id: Id
    kind: Literal["record", "document", "transcript"]
    locator: Text  # official URL plus page, debate timestamp or Hansard column
    text: Text
    window: Window | None = None


class Target(Model):
    id: Id
    kind: Kind
    check: Text
    locator: Text  # independently inspectable; absence needs a scoped question


class Case(Model):
    setting: Setting | None = None
    id: Id
    config: Text  # model/revision, reasoning, prompt version, decoding settings
    clearance: Text  # basis for private local use, not permission to send externally
    reference_by: Literal["human", "agent"]
    sources: list[Source] = Field(min_length=2)
    reference: list[Target] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_and_paired(self):
        for rows in (self.sources, self.reference):
            if len({r.id for r in rows}) != len(rows):
                raise ValueError("duplicate IDs")
        if not any(s.kind == "transcript" for s in self.sources) or not any(
            s.kind == "record" for s in self.sources
        ):
            raise ValueError("both official record and transcript required")
        return self


class Cite(Model):
    source: Id
    quote: Text


class Claim(Model):
    text: Text
    kind: Kind
    cites: list[Cite]


class Response(Model):
    packet_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    actual_config: Text
    latency_s: Measure | None
    direct_cost_eur: Measure | None
    claims: list[Claim] = Field(max_length=4)


class Mark(Model):
    status: Literal["supported", "unsupported", "contradicted", "ambiguous"]
    covers: list[Id]
    critical: Literal["none", "decision", "negation", "number_date", "speaker", "privacy"]
    note: Text  # private source locator or explanation for the decision


class Grade(Model):
    review_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reviewer: Literal["human", "agent"]
    labels_were_hidden: bool
    review_minutes: dict[str, Measure | None]
    marks: dict[str, list[Mark]]


def hash_json(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 16_000_000:
        raise ValueError("missing, linked or oversized input")
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, obj):
    private_write(path, json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def safe_directory(path, *, create=False):
    # Reject paths inside *any* checkout, including worktrees, and symlinked parents.
    path = path.absolute()
    if path != path.resolve() or any((p / ".git").exists() for p in (path, *path.parents)):
        raise ValueError("run outside version control, without symlink paths")
    if create:
        path.mkdir(mode=0o700, exist_ok=False)
    if not path.is_dir() or path.stat().st_mode & 0o077:
        raise ValueError("private 0700 run directory required")
    return path


def prepare(case, run, prompt):
    if not prompt.strip():
        raise ValueError("nonempty writer prompt required")
    run = safe_directory(run, create=True)
    state = {"case": case.model_dump(exclude_none=True), "packets": {}}
    for arm in ARMS:
        sources = [
            s.model_dump(exclude_none=True)
            for s in case.sources
            if arm == "plus" or s.kind != "transcript"
        ]
        packet = {"prompt": prompt.strip(), "config": case.config, "sources": sources}
        if case.setting:
            packet["setting"] = case.setting.model_dump()
        digest = hash_json(packet)
        write(run / (arm + ".json"), {**packet, "packet_sha256": digest})
        state["packets"][arm] = digest
    write(run / "registration.json", state)
    return hash_json(state)


def registration(run):
    state = read(run / "registration.json")
    case = Case.model_validate(state["case"])
    for arm in ARMS:
        packet = read(run / (arm + ".json"))
        claimed = packet.pop("packet_sha256")
        if hash_json(packet) != claimed or claimed != state["packets"][arm]:
            raise ValueError("writer packet changed after registration")
    return state, case


def blind(run, files, preregistered_sha256):
    run = safe_directory(run)
    state, case = registration(run)
    if hash_json(state) != preregistered_sha256:
        raise ValueError("registration changed since the experiment was specified")
    outputs = {}
    for arm, file in zip(ARMS, files, strict=True):
        response = Response.model_validate(read(file))
        if response.packet_sha256 != state["packets"][arm] or response.actual_config != case.config:
            raise ValueError("wrong input packet or incomparable model configuration")
        outputs[arm] = response.model_dump()
    # Do not expose the unblinding key, arm metadata or latency to the reviewer.
    order = list(ARMS)
    secrets.SystemRandom().shuffle(order)
    review = {
        "reference": state["case"]["reference"],
        "sources": state["case"]["sources"],
        "candidates": {label: outputs[arm]["claims"] for label, arm in zip("XY", order)},
    }
    key = {
        "order": order,
        "nonce": secrets.token_hex(32),
        "registration_sha256": hash_json(state),
        "stats": {
            arm: {k: outputs[arm][k] for k in ("latency_s", "direct_cost_eur")} for arm in ARMS
        },
    }
    review["assignment_commitment"] = hash_json(key)
    directory = run / "review"
    directory.mkdir(mode=0o700)  # fail if a blind already exists; never rerandomize it
    write(directory / "packet.json", review)
    write(
        directory / "blank.json",
        {
            "review_sha256": hash_json(review),
            "reviewer": None,
            "labels_were_hidden": None,
            "review_minutes": {"X": None, "Y": None},
            "marks": {
                k: [{"status": None, "covers": [], "critical": None, "note": ""} for _ in claims]
                for k, claims in review["candidates"].items()
            },
        },
    )
    write(run / "key.json", key)


def score(run, grade):
    run = safe_directory(run)
    state, case = registration(run)
    review = read(run / "review/packet.json")
    key = read(run / "key.json")
    digest = hash_json(review)
    if (
        digest != grade.review_sha256
        or hash_json(key) != review["assignment_commitment"]
        or sorted(key["order"]) != sorted(ARMS)
        or (hash_json(state) != key["registration_sha256"])
    ):
        raise ValueError("review packet or registration changed")
    if set(grade.marks) != set("XY") or set(grade.review_minutes) != set("XY"):
        raise ValueError("both candidates required")
    refs = {r.id: r.kind for r in case.reference}
    counts = dict(Counter(refs.values()))
    metrics = {}
    covered_by_arm = {}
    for label, arm in zip("XY", key["order"], strict=True):
        sources = {s.id: s for s in case.sources if arm == "plus" or s.kind != "transcript"}
        claims = review["candidates"][label]
        marks = grade.marks[label]
        if len(claims) != len(marks):
            raise ValueError("one review per claim required")
        covered = set()
        statuses = Counter()
        for row, mark in zip(claims, marks, strict=True):
            claim = Claim.model_validate(row)
            exact = bool(claim.cites) and all(
                c.source in sources and c.quote in sources[c.source].text for c in claim.cites
            )
            decision_record = any(
                c.source in sources and sources[c.source].kind == "record" for c in claim.cites
            )
            if mark.status == "supported" and (
                not exact
                or (claim.kind == "decision" and not decision_record)
                or mark.critical != "none"
            ):
                raise ValueError(
                    "supported mark lacks valid citation/official decision or conflicts with critical error"
                )
            if mark.covers and (
                mark.status != "supported" or any(refs.get(i) != claim.kind for i in mark.covers)
            ):
                raise ValueError("target coverage must be supported and match the registered kind")
            covered.update(mark.covers)
            statuses[mark.status] += 1
            statuses["critical"] += int(mark.critical != "none")
        covered_by_arm[arm] = covered
        metrics[arm] = {
            "claims": len(claims),
            "supported": statuses["supported"],
            "unsupported": statuses["unsupported"],
            "ambiguous": statuses["ambiguous"],
            "contradicted": statuses["contradicted"],
            "critical": statuses["critical"],
            "covered": dict(Counter(refs[i] for i in covered)),
            "omitted_targets": len(refs) - len(covered),
            "review_minutes": grade.review_minutes[label],
            **key["stats"][arm],
        }
    context = {k for k, kind in refs.items() if kind == "context"}
    plus = covered_by_arm["plus"]
    base = covered_by_arm["documents"]
    return {
        "paired_cases": 1,
        "targets": counts,
        "metrics": metrics,
        "new_supported_context": len((plus - base) & context),
        "lost_previously_covered": len(base - plus),
        "reference_by": case.reference_by,
        "reviewer": grade.reviewer,
        "labels_hidden_from_reviewer": grade.labels_were_hidden,
        "decision": "block_candidate"
        if metrics["plus"]["critical"]
        else "inconclusive_single_case",
    }


def suite(entries):
    """Keep the paired denominators: do not count a rerun of an easy case as new evidence."""
    seen, fingerprints, changes = set(), set(), Counter()
    for run, grade in entries:
        result = score(run, Grade.model_validate(read(grade)))
        _, case = registration(run)
        fingerprint = hash_json(sorted((s.locator, s.text) for s in case.sources))
        if case.id in seen or fingerprint in fingerprints:
            raise ValueError("duplicate independent case")
        seen.add(case.id)
        fingerprints.add(fingerprint)
        changes["cases_with_new_context"] += bool(result["new_supported_context"])
        changes["cases_losing_coverage"] += bool(result["lost_previously_covered"])
        changes["cases_with_candidate_critical_error"] += bool(
            result["metrics"]["plus"]["critical"]
        )
        changes["human_reference_and_blind_human_review"] += (
            case.reference_by == result["reviewer"] == "human"
            and result["labels_hidden_from_reviewer"]
        )
        a, b = [result["metrics"][arm]["review_minutes"] for arm in ARMS]
        if a is not None and b is not None:
            changes["cases_with_measured_review_time"] += 1
            changes["extra_review_minutes_over_measured_cases"] += b - a
    return {
        "paired_cases": len(seen),
        **changes,
        "decision": "block_candidate"
        if changes["cases_with_candidate_critical_error"]
        else "no_automatic_rollout",
    }


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("case", type=Path)
    p.add_argument("--prompt", required=True, type=Path)
    p.add_argument("run", type=Path)
    p = sub.add_parser("blind")
    p.add_argument("run", type=Path)
    p.add_argument("--registration", required=True)
    p.add_argument("outputs", nargs=2, type=Path, metavar=("DOCUMENTS", "PLUS"))
    p = sub.add_parser("score")
    p.add_argument("run", type=Path)
    p.add_argument("grade", type=Path)
    p = sub.add_parser("suite")
    p.add_argument(
        "--pair", nargs=2, action="append", type=Path, required=True, metavar=("RUN", "GRADE")
    )
    args = cli.parse_args(argv)
    try:
        if args.action == "prepare":
            print(
                prepare(
                    Case.model_validate(read(args.case)),
                    args.run,
                    args.prompt.read_text(encoding="utf-8"),
                )
            )
        elif args.action == "blind":
            blind(args.run, args.outputs, args.registration)
        elif args.action == "suite":
            print(json.dumps(suite(args.pair), indent=2))
        else:
            print(json.dumps(score(args.run, Grade.model_validate(read(args.grade))), indent=2))
    except (OSError, KeyError, TypeError, ValueError, ValidationError):
        cli.exit(
            2,
            "Entrada, configuració o revisió no verificable. Consulta la guia privada d’avaluació.\n",
        )


if __name__ == "__main__":
    main()
