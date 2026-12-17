import argparse
import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .collect import Web, collect
from .editor import compose_edition, enrich, newsletter, report, write
from .publish import publish
from .store import config, connect


def main():
    parser = argparse.ArgumentParser(description="En clar · eines de redacció")
    parser.add_argument(
        "action", choices=["collect", "compose", "draft", "email", "enrich", "publish", "status"]
    )
    parser.add_argument("town")
    parser.add_argument("--month")
    parser.add_argument("--ocr", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    town = args.town
    cfg = config(town)
    today = datetime.now(ZoneInfo(cfg["timezone"])).date()
    month = args.month or str(today.replace(day=1) - timedelta(days=1))[:7]
    if args.action == "email":
        write(town, month + ".html", newsletter(town, month, os.environ["SITE_URL"]))
        return
    db = connect()
    try:
        if args.action == "collect":
            web = Web()
            try:
                result = collect(db, town, web, ocr=args.ocr)
            finally:
                web.client.close()
            write(town, "coverage.json", json.dumps(result, ensure_ascii=False, indent=2))
            print(
                result["checked"],
                "consultes,",
                result["changes"],
                "canvis,",
                len(result["errors"]),
                "incidències",
            )
            if result["errors"]:
                raise SystemExit(2)
        elif args.action == "publish":
            changed, count = publish(db, town)
            print(
                count,
                "novetats públiques",
                "(actualitzat)" if changed else "(sense canvis)",
            )
        elif args.action == "compose":
            edition, outcome, target = compose_edition(db, town, month, force=args.force)
            print(
                f"{target} ({len(edition['articles'])} articles, model {outcome.provider}/{outcome.model})"
            )
        elif args.action == "draft":
            candidates = []
            write(town, month + ".md", report(db, town, month, candidates))
            write(
                town,
                month + ".draft.json",
                json.dumps(
                    {"status": "draft", "period": month, "articles": candidates},
                    ensure_ascii=False,
                    indent=2,
                ),
            )
        elif args.action == "enrich":
            if os.getenv("ENABLE_AI") != "yes":
                raise SystemExit(
                    "IA desactivada. Revisa el pressupost i la privacitat abans d’activar-la."
                )
            print(enrich(db, town), "notes per revisar")
        else:
            print(
                db.execute(
                    "SELECT COUNT(*) AS versions,COUNT(DISTINCT url) AS documents FROM versions WHERE town=?",
                    town,
                )
            )
            print(
                db.execute("SELECT url,error FROM checks WHERE town=? AND error IS NOT NULL", town)
            )
    finally:
        db.close()


if __name__ == "__main__":
    main()
