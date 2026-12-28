"""One reviewed proposal; the Agent owns serialization, not the user.

The current YAML remains the compatibility write authority during migration.
"""
from __future__ import annotations
import argparse
import fcntl
import json
import os
import tempfile
from pathlib import Path
import yaml
from psycopg.types.json import Jsonb
from import_profile import ROOT,HERE,connect,digest,import_corpus,validate_master_cv

JOURNAL_NAME=".profile-apply-journal"

def sync_directory(path:Path):
    fd=os.open(path,os.O_RDONLY)
    try:os.fsync(fd)
    finally:os.close(fd)

def replace_file(path:Path,data:bytes):
    tmp=None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
            f.write(data);f.flush();os.fsync(f.fileno());tmp=Path(f.name)
        os.chmod(tmp,0o600);os.replace(tmp,path);sync_directory(path.parent)
    finally:
        if tmp is not None and tmp.exists():tmp.unlink()

def write_journal(path:Path,record:dict):
    if path.is_symlink():raise ValueError("Unsafe profile apply journal")
    replace_file(path,json.dumps(record,sort_keys=True,separators=(",",":")).encode())

def recover_apply_journal(root:Path,dsn=None):
    private=root/"meta/career-db";journal=private/JOURNAL_NAME
    if not journal.exists():return False
    if journal.is_symlink() or not journal.is_file() or journal.stat().st_size>4096:
        raise RuntimeError("Unsafe profile apply journal; manual recovery required")
    try:record=json.loads(journal.read_text())
    except (OSError,ValueError) as exc:raise RuntimeError("Invalid profile apply journal; manual recovery required") from exc
    proposal_id=record.get("proposal_id");base_revision=record.get("base_revision");target_revision=record.get("target_revision")
    if not all(isinstance(x,str) and len(x)==64 for x in (proposal_id,base_revision,target_revision)):
        raise RuntimeError("Invalid profile apply journal; manual recovery required")
    master=root/"meta/master_cv.yaml"
    if master.is_symlink():raise RuntimeError("Unsafe master profile during recovery")
    backup=private/("profile-before-"+base_revision+".yaml")
    if not backup.is_file() or backup.is_symlink() or digest(backup.read_bytes())!=base_revision:
        raise RuntimeError("Profile recovery backup is missing or changed")
    with connect(root,dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT base_revision,proposed_yaml,status FROM career.profile_proposal WHERE proposal_id=%s FOR UPDATE",(proposal_id,))
            row=cur.fetchone()
            if not row or row[0]!=base_revision or digest(bytes(row[1]))!=target_revision:
                raise RuntimeError("Profile recovery record does not match proposal")
            current=digest(master.read_bytes())
            if row[2]=="pending":
                if current==target_revision:replace_file(master,backup.read_bytes())
                elif current!=base_revision:raise RuntimeError("Master changed during interrupted profile apply")
            elif row[2]=="applied":
                if current!=target_revision:raise RuntimeError("Applied proposal and master profile disagree")
            elif current!=base_revision:
                raise RuntimeError("Rejected proposal and master profile disagree")
    journal.unlink();sync_directory(private)
    return True

def is_example(data):
    return str(data.get("metadata",{}).get("owner","")).strip().casefold()=="alex example" or str(data.get("personal_information",{}).get("full_name","")).strip().casefold()=="alex example"

def validated(data:bytes,folder:Path):
    if len(data)>4_000_000:raise ValueError("Profile too large")
    with tempfile.NamedTemporaryFile(dir=folder,suffix=".yaml") as f:
        f.write(data);f.flush()
        result=validate_master_cv(Path(f.name))
        if not result["ok"]:raise ValueError("Schema validation: "+"; ".join(result["errors"][:8]))
    p=yaml.safe_load(data)
    if is_example(p):raise ValueError("Example profile cannot be activated")
    return p

def summary(old,new):
    a={} if is_example(old) else {c["id"]:c for c in old["claim_registry"]}
    b={c["id"]:c for c in new["claim_registry"]}
    removed=sorted(a.keys()-b.keys())
    if removed:raise ValueError("Do not delete historical claims: retain stable IDs with revised eligibility")
    changed=sorted(k for k in a.keys()&b.keys() if a[k]!=b[k])
    added=sorted(b.keys()-a.keys())
    e={} if is_example(old) else {i["id"]:i for i in old["evidence_registry"]}
    f={i["id"]:i for i in new["evidence_registry"]}
    if e.keys()-f.keys():raise ValueError("Do not delete historical evidence")
    return {"added_evidence":sorted(f.keys()-e.keys()),"changed_evidence":sorted(k for k in e.keys()&f.keys() if e[k]!=f[k]),
            "first_profile":is_example(old),"added_claims":added,"changed_claims":changed,
            "eligible_claims":sum(c.get("cv_eligible") and c.get("status") in {"verified","self_reported"} for c in b.values()),
            "evidence_count":len(new["evidence_registry"]),"requires_owner_approval":True}

def sources(conn, ids):
    if not ids or ids != sorted(set(ids)):
        raise ValueError("Cite distinct staged source IDs")
    rows = conn.execute("""SELECT source_id,sha256 FROM career.intake_source
        WHERE source_id=ANY(%s) AND review_status<>'excluded'
        AND collection NOT LIKE 'synthetic-%%' ORDER BY source_id FOR SHARE""", (ids,)).fetchall()
    if set(dict(rows)) != set(ids):
        raise ValueError("Unknown or excluded source")
    return dict(rows)


def identity(base, target, refs, current):
    context = [digest(base), digest(target), refs, current]
    return digest(json.dumps(context, sort_keys=True).encode())


def stage(conn, root:Path, proposed_yaml:str, source_ids:list[str], *, expected=None):
    from profile_store import head, require_current
    source = root/"meta/master_cv.yaml"
    if not source.is_file() or source.is_symlink():
        raise ValueError("Initialize workspace before proposing")
    oldraw = source.read_bytes()
    if expected and digest(oldraw) != expected:
        raise ValueError("Stale base revision")
    raw = proposed_yaml.encode()
    new = validated(raw, source.parent)
    old = yaml.safe_load(oldraw)
    changes = summary(old, new)
    changes["sections"] = sorted(k for k in old.keys()|new.keys() if old.get(k)!=new.get(k))
    ids = sorted(set(source_ids))
    conn.execute((HERE/"schema.sql").read_text())
    current = head(conn)
    require_current(conn, digest(oldraw))
    refs = sources(conn, ids)
    changes.update(source_hashes=refs, base_generation=current[1] if current else None)
    pid = identity(oldraw, raw, refs, current)
    conn.execute("""INSERT INTO career.profile_proposal
        (proposal_id,base_revision,proposed_yaml,source_ids,summary)
        VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (pid,digest(oldraw),raw,Jsonb(ids),Jsonb(changes)))
    status = conn.execute("SELECT status FROM career.profile_proposal WHERE proposal_id=%s",
                          (pid,)).fetchone()[0]
    return {"proposal_id":pid,"summary":changes,"status":status,
            "note":"Review exact changes, cited sources and boundaries before Owner approval."}


def stage_delta(conn, root, base_revision, claims, evidence, source_ids):
    raw = (root/"meta/master_cv.yaml").read_bytes()
    if digest(raw) != base_revision:
        raise ValueError("Stale base revision")
    profile = yaml.safe_load(raw)
    review = []
    for field,items in (("claim_registry",claims),("evidence_registry",evidence)):
        registry = profile[field]
        positions = {item["id"]:i for i,item in enumerate(registry)}
        seen = set()
        for item in items:
            key = item["id"]
            if not key or key in seen:
                raise ValueError("Duplicate or missing ID")
            seen.add(key)
            i = positions.get(key)
            before = None if i is None else registry[i]
            if before == item:
                continue
            review.append(dict(field=field, id=key, before=before, after=item))
            if i is None:
                registry.append(item)
            else:
                registry[i] = item
    if not review:
        raise ValueError("No changes")
    payload = yaml.safe_dump(profile, allow_unicode=True, sort_keys=False)
    if yaml.safe_load(payload) != profile:
        raise ValueError("YAML round trip changed fields")
    result = stage(conn, root, payload, source_ids, expected=base_revision)
    result["review"] = review
    return result


def apply(root:Path,proposal_id:str,dsn=None):
    private=root/"meta/career-db";private.mkdir(mode=0o700,parents=True,exist_ok=True)
    master=root/"meta/master_cv.yaml"
    with (private/"profile-write.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        recover_apply_journal(root,dsn)
        previous=None
        journal=private/JOURNAL_NAME
        journal_written=False
        try:
            with connect(root,dsn) as conn:
                from profile_store import head, advance
                from import_profile import store_revision
                conn.execute("SELECT pg_advisory_xact_lock(9276341)")
                current=head(conn,lock=True)
                with conn.cursor() as cur:
                    cur.execute("SELECT base_revision,proposed_yaml,status,source_ids,summary FROM career.profile_proposal WHERE proposal_id=%s FOR UPDATE",(proposal_id,))
                    row=cur.fetchone()
                if not row or row[2]!="pending":raise ValueError("Pending proposal not found")
                if master.is_symlink():raise ValueError("Unsafe master path")
                previous=master.read_bytes();raw=bytes(row[1])
                if digest(previous)!=row[0]:raise ValueError("Profile changed; regenerate proposal")
                validated(raw,master.parent)
                refs=sources(conn,row[3])
                if refs!=row[4].get("source_hashes") or identity(previous,raw,refs,current)!=proposal_id:
                    raise ValueError("Proposal, sources or generation changed. Restage and review.")
                if current:
                    if current[0]!=row[0]:raise ValueError("Stale compatibility file")
                    result=store_revision(root,raw,connection=conn,expected_head=current)
                    updated=advance(conn,current,digest(raw),proposal_id)
                    marked=conn.execute("UPDATE career.profile_proposal SET status='applied' "
                                        "WHERE proposal_id=%s AND status='pending'",(proposal_id,))
                    if marked.rowcount!=1:raise RuntimeError("Proposal state changed")
                    return {"applied":proposal_id,"import":result,"head":updated,
                            "next":"Export committed head and update index"}
                backup=private/("profile-before-"+row[0]+".yaml")
                if backup.exists() and backup.read_bytes()!=previous:raise RuntimeError("Backup collision")
                if not backup.exists():
                    with backup.open("xb") as f:f.write(previous)
                    backup.chmod(0o600)
                    sync_directory(private)
                write_journal(journal,{"proposal_id":proposal_id,"base_revision":row[0],"target_revision":digest(raw)})
                journal_written=True
                replace_file(master,raw)
                result=import_corpus(root,dsn,connection=conn)
                with conn.cursor() as cur:
                    cur.execute("UPDATE career.profile_proposal SET status='applied' WHERE proposal_id=%s AND status='pending'",(proposal_id,))
                    if cur.rowcount!=1:raise RuntimeError("Proposal state changed")
        except Exception:
            if journal_written:
                recover_apply_journal(root,dsn)
            raise
        if journal_written:
            journal.unlink();sync_directory(private)
        return {"applied":proposal_id,"import":result,"next":"Reindex the profile before drafting."}

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("proposal_id");p.add_argument("--owner-approved",action="store_true")
    a=p.parse_args()
    if not a.owner_approved:p.error("Explicit Owner approval of this exact proposal is required")
    print(json.dumps(apply(ROOT,a.proposal_id,os.environ.get("CAREER_DATABASE_URL")),indent=2))
