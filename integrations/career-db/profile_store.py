"""Transactional profile head for isolated migration rehearsals.

A head is created explicitly on a restored copy only. Never infer authority
from a revision timestamp. Legacy readers require an exact compatibility file.
"""
import json
import yaml
from import_profile import digest, serializable

VERSION = 1


def head(conn, *, lock=False):
    if not conn.execute("SELECT to_regclass('career.profile_head')").fetchone()[0]:
        return None
    row = conn.execute("SELECT version, revision_id, generation FROM career.profile_head "
                       "WHERE singleton" + (" FOR UPDATE" if lock else "")).fetchone()
    if not row or row[0] != VERSION:
        raise RuntimeError("Missing or unsupported profile head")
    return row[1:]


def exact(conn, revision):
    row = conn.execute("SELECT original_yaml,profile FROM career.revision WHERE revision_id=%s",
                       (revision,)).fetchone()
    if not row or digest(bytes(row[0])) != revision or serializable(yaml.safe_load(row[0])) != row[1]:
        raise RuntimeError("Profile bytes or JSON mismatch")
    for table, field, key in (("claim", "claim_registry", "claim_id"),
                              ("evidence", "evidence_registry", "evidence_id"),
                              ("role_family", "role_families", "role_id")):
        expected = row[1][field]
        if isinstance(expected, list):
            expected = {item["id"]: item for item in expected}
        got = dict(conn.execute(f"SELECT {key},payload FROM career.{table} WHERE revision_id=%s",
                                (revision,)).fetchall())
        if got != expected:
            raise RuntimeError(f"Normalized {table} mismatch")
    for suffix, key, field in (("evidence","evidence_id","evidence"),("role","role_id","role_families")):
        got = set(conn.execute(f"SELECT claim_id,{key} FROM career.claim_{suffix} WHERE revision_id=%s",
                               (revision,)).fetchall())
        if got != {(c["id"], item) for c in row[1]["claim_registry"] for item in c[field]}:
            raise RuntimeError(f"Normalized {suffix} links mismatch")
    return bytes(row[0])


def migrate_copy(conn, raw):
    if conn.info.dbname != "fixture" or conn.info.user != "fixture":
        raise RuntimeError("Migration is restricted to the disposable fixture database")
    conn.execute("SELECT pg_advisory_xact_lock(9276341)")
    revision = digest(raw)
    if exact(conn, revision) != raw:
        raise RuntimeError("Base mismatch")
    current = head(conn, lock=True)
    if current:
        if current[0] != revision:
            raise RuntimeError("Already migrated with a different head")
        return current
    conn.execute("""
        CREATE TABLE career.profile_head (
            singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton),
            version integer NOT NULL, revision_id text NOT NULL REFERENCES career.revision,
            generation bigint NOT NULL CHECK(generation>=0));
        CREATE TABLE career.profile_history (
            generation bigint PRIMARY KEY, revision_id text NOT NULL REFERENCES career.revision,
            proposal_id text UNIQUE REFERENCES career.profile_proposal,
            operation text NOT NULL CHECK(operation IN ('baseline','apply','rollback')),
            recorded_at timestamptz NOT NULL DEFAULT now())
    """)
    conn.execute("INSERT INTO career.profile_head(version,revision_id,generation) VALUES(%s,%s,0)",
                 (VERSION, revision))
    conn.execute("INSERT INTO career.profile_history VALUES(0,%s,NULL,'baseline')", (revision,))
    return head(conn)


def advance(conn, expected, target, pid=None):
    if head(conn, lock=True) != expected:
        raise ValueError("Stale profile generation")
    if pid is None and not conn.execute(
            "SELECT 1 FROM career.profile_history WHERE revision_id=%s", (target,)).fetchone():
        raise ValueError("Rollback requires a previously active revision")
    exact(conn, target)
    generation = expected[1]+1
    conn.execute("INSERT INTO career.profile_history(generation,revision_id,proposal_id,operation) "
                 "VALUES(%s,%s,%s,%s)", (generation, target, pid, 'apply' if pid else 'rollback'))
    conn.execute("UPDATE career.profile_head SET revision_id=%s,generation=%s WHERE singleton",
                 (target, generation))
    return target, generation


def export_copy(conn, root, previous):
    from profile_proposal import replace_file
    current = head(conn, lock=True)
    if not current:
        raise ValueError("No database head")
    raw = exact(conn, current[0])
    path = root/"meta/master_cv.yaml"
    prior = conn.execute("SELECT revision_id FROM career.profile_history WHERE generation=%s",
                         (current[1]-1,)).fetchone()
    if previous != current[0] and prior != (previous,):
        raise RuntimeError("Export requires the previous committed head")
    if path.is_symlink() or digest(path.read_bytes()) not in {previous,current[0]}:
        raise RuntimeError("Compatibility file changed independently")
    if path.read_bytes() != raw:
        replace_file(path,raw)
    if path.read_bytes() != raw:
        raise RuntimeError("Compatibility export failed")
    return current


def require_current(conn, revision):
    current = head(conn)
    if current and current[0] != revision:
        raise RuntimeError("Compatibility file stale. Export the committed head before reading.")
