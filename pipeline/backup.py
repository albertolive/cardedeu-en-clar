"""Private, read-only snapshot of an En Clar store into a new SQLite file.

Run between collection jobs. One store may contain multiple municipalities.
"""

from datetime import UTC, datetime

from .store import VAR, Local, connect, migrate

TABLES = ("versions", "summaries", "checks", "quota", "rejected_notes", "metadata", "media")


def snapshot(source, target):
    migrate(target)
    counts = {}
    for table in TABLES:
        count = 0
        cursor = 0
        while True:
            batch = source.execute(
                f"SELECT rowid AS _seq,* FROM {table} WHERE rowid>? ORDER BY rowid LIMIT 50", cursor
            )
            if not batch:
                break
            fields = [name for name in batch[0] if name != "_seq"]
            sql = f"INSERT INTO {table}({','.join(fields)}) VALUES({','.join('?' for _ in fields)})"
            with target.db:
                target.db.executemany(sql, [[r[key] for key in fields] for r in batch])
            cursor = batch[-1]["_seq"]
            count += len(batch)
        if count != source.execute(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]:
            raise RuntimeError("El recompte ha canviat. Atura les escriptures i repeteix la còpia.")
        counts[table] = count
    if target.db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise RuntimeError("Còpia incoherent")
    return counts


if __name__ == "__main__":
    source = connect()
    dest = VAR / datetime.now(UTC).strftime("backup-%Y%m%d-%H%M%S.sqlite")
    temp = dest.with_suffix(".partial")
    temp.touch(exist_ok=False, mode=0o600)
    target = Local(temp)
    try:
        counts = snapshot(source, target)
    finally:
        target.close()
        source.close()
    temp.rename(dest)
    print(dest, counts)
