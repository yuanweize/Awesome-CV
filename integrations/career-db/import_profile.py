#!/usr/bin/env python3
"""Stage a lossless, versioned private career corpus in PostgreSQL. Never changes the source."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import psycopg
import yaml
from psycopg.types.json import Jsonb

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPTS = ROOT / "skills/evidence-first-cv/scripts"
sys.path.insert(0, str(SCRIPTS))
from validate_master_cv import validate_master_cv

TEXT_SUFFIXES = {".md", ".yaml", ".yml", ".json", ".txt", ".tex", ".csv"}
ASSET_ROOTS = {
    "meta/evidence": "evidence_discovery",
    "meta/inventory": "inventory_discovery",
    "meta/audits": "audit_history",
    "meta/applications": "application_history",
    "meta/title_catalogs": "positioning_history",
    "archive": "archive_history",
    "workspace/profiles": "profile_history",
}

def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def serializable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=lambda obj: obj.isoformat(), ensure_ascii=False))

def read_asset(path: Path, category: str, root: Path) -> tuple:
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root):
        raise ValueError(f"Unsafe asset: {path}")
    blob = path.read_bytes()
    return (path.relative_to(root).as_posix(), digest(blob), len(blob), category,
            blob if path.suffix.lower() in TEXT_SUFFIXES else None)

def collect_assets(root: Path) -> list[tuple]:
    rows = []
    for rel, category in ASSET_ROOTS.items():
        base = root / rel
        if not base.exists():
            continue
        if base.is_symlink():
            raise ValueError(f"Symlink directory: {base}")
        for path in sorted(base.rglob("*")):
            if path.is_symlink() or not path.is_file():
                continue
            if path.suffix.lower() in {".log", ".aux", ".out", ".fls", ".fdb_latexmk", ".pyc"}:
                continue
            rows.append(read_asset(path, category, root))
    for path in sorted((root / "meta").iterdir()):
        if path.name != "master_cv.yaml" and not path.is_symlink() and path.is_file() and path.suffix.lower() in TEXT_SUFFIXES:
            rows.append(read_asset(path, "registry_history", root))
    return sorted(rows, key=lambda row: row[0])

def connect(root: Path, dsn: str | None):
    if dsn:
        return psycopg.connect(dsn, connect_timeout=5)
    password = (root / "meta/career-db/db_password").read_text().strip()
    return psycopg.connect(host="127.0.0.1", port=15467, dbname="career",
                           user="career", password=password, connect_timeout=5)

def import_corpus(root: Path, dsn: str | None = None, connection=None) -> dict:
    root = root.resolve()
    master = root / "meta/master_cv.yaml"
    if master.is_symlink():
        raise ValueError("Master YAML must not be a symlink")
    raw = master.read_bytes()
    checked = validate_master_cv(master)
    if not checked["ok"]:
        raise ValueError("Master validation failed; no data was imported")
    if raw != master.read_bytes():
        raise ValueError("Master changed during validation; retry")
    return store_revision(root, raw, dsn=dsn, connection=connection)


def store_revision(root, raw, *, dsn=None, connection=None, expected_head=None):
    """Common projection of a validated immutable snapshot for both write modes."""
    from profile_store import head
    profile = serializable(yaml.safe_load(raw))
    revision = digest(raw)
    claims = profile["claim_registry"]
    evidence = profile["evidence_registry"]
    roles = profile["role_families"]
    assets = collect_assets(root)
    corpus = digest(json.dumps([revision, [(a[0], a[1], a[3]) for a in assets]],
                               ensure_ascii=False, separators=(",", ":")).encode())
    transaction = connect(root, dsn) if connection is None else nullcontext(connection)
    with transaction as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(9276341)")
            current = head(conn, lock=True)
            if current != expected_head:
                if not current or expected_head or current[0] != revision:
                    raise RuntimeError("Refusing independent import into a migrated database")
            if expected_head is None and (root/"meta/master_cv.yaml").read_bytes() != raw:
                raise RuntimeError("Profile changed before import")
            cur.execute((HERE / "schema.sql").read_text())
            cur.execute("INSERT INTO career.revision (revision_id,schema_version,original_yaml,profile) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                        (revision, profile["schema_version"], raw, Jsonb(profile)))
            cur.executemany("INSERT INTO career.claim VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                            [(revision,c["id"],c["status"],c["cv_eligible"],c["subject"],c["statement"],Jsonb(c)) for c in claims])
            cur.executemany("INSERT INTO career.evidence VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                            [(revision,e["id"],Jsonb(e)) for e in evidence])
            cur.executemany("INSERT INTO career.role_family VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                            [(revision,k,Jsonb(v)) for k,v in roles.items()])
            cur.executemany("INSERT INTO career.claim_evidence VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                            [(revision,c["id"],e) for c in claims for e in c["evidence"]])
            cur.executemany("INSERT INTO career.claim_role VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                            [(revision,c["id"],r) for c in claims for r in c["role_families"]])
            cur.execute("INSERT INTO career.import_run (corpus_id,revision_id) VALUES (%s,%s) ON CONFLICT DO NOTHING", (corpus,revision))
            cur.executemany("INSERT INTO career.asset (path,sha256,byte_size,category,raw_content) VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING", assets)
            cur.executemany("INSERT INTO career.import_asset VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                            [(corpus,a[0],a[1]) for a in assets])
            cur.execute("SELECT original_yaml,profile FROM career.revision WHERE revision_id=%s", (revision,))
            returned_raw, returned_profile = cur.fetchone()
            if bytes(returned_raw) != raw or returned_profile != profile:
                raise RuntimeError("Lossless profile round-trip failed")
            checks = {
                "claims": ("SELECT count(*) FROM career.claim WHERE revision_id=%s", revision, len(claims)),
                "evidence": ("SELECT count(*) FROM career.evidence WHERE revision_id=%s", revision, len(evidence)),
                "role_families": ("SELECT count(*) FROM career.role_family WHERE revision_id=%s", revision, len(roles)),
                "claim_evidence_links": ("SELECT count(*) FROM career.claim_evidence WHERE revision_id=%s", revision, sum(len(set(c["evidence"])) for c in claims)),
                "claim_role_links": ("SELECT count(*) FROM career.claim_role WHERE revision_id=%s", revision, sum(len(set(c["role_families"])) for c in claims)),
                "assets": ("SELECT count(*) FROM career.import_asset WHERE corpus_id=%s", corpus, len(assets)),
            }
            result = {}
            for name,(sql,key,expected) in checks.items():
                cur.execute(sql,(key,))
                actual = cur.fetchone()[0]
                if actual != expected:
                    raise RuntimeError(f"{name}: expected {expected}, found {actual}")
                result[name] = actual
            cur.execute("SELECT a.path,a.sha256,a.raw_content FROM career.import_asset i JOIN career.asset a USING (path,sha256) WHERE i.corpus_id=%s", (corpus,))
            stored = {path:(sha,bytes(blob) if blob is not None else None) for path,sha,blob in cur.fetchall()}
            if stored != {a[0]:(a[1],a[4]) for a in assets}:
                raise RuntimeError("Asset round-trip failed")
            cur.execute("SELECT extversion FROM pg_extension WHERE extname='vector'")
            result["pgvector"] = cur.fetchone()[0]
    return {"revision": revision, "corpus": corpus, "lossless": True, **result,
            "text_assets": sum(a[4] is not None for a in assets),
            "binary_references": sum(a[4] is None for a in assets),
            "eligible_claims": sum(c["cv_eligible"] and c["status"] in {"verified","self_reported"} for c in claims)}

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    print(json.dumps(import_corpus(args.root, os.environ.get("CAREER_DATABASE_URL")), indent=2))
