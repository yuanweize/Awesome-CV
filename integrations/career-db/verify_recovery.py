"""Opt-in crash test with a disposable loopback PostgreSQL and fictional profile.

Run with the base career-db requirements. Requires a local Docker daemon and
the compose image already installed. Optional arguments DUMP MASTER restore
a trusted snapshot and rehearse a migration on a disposable copy only.
"""
from pathlib import Path
import os
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

import psycopg
import profile_proposal as proposal
from import_profile import ROOT, HERE, digest

IMAGE = "pgvector/pgvector:0.8.7-pg17-trixie"


def docker(*args, **kwargs):
    return subprocess.check_output(["docker", *args], text=True, **kwargs).strip()


def interrupt(root, proposal_id, dsn, phase):
    # Instrument the two boundaries in a dedicated subprocess only.
    original_import = proposal.import_corpus
    original_unlink = Path.unlink

    def after_insert(*args, **kwargs):
        result = original_import(*args, **kwargs)
        if phase == "before_commit":
            os.kill(os.getpid(), signal.SIGKILL)
        return result

    def before_unlink(path, *args, **kwargs):
        if phase == "after_commit" and path == root / "meta/career-db" / proposal.JOURNAL_NAME:
            os.kill(os.getpid(), signal.SIGKILL)
        return original_unlink(path, *args, **kwargs)

    with patch.object(proposal, "import_corpus", after_insert), patch.object(Path, "unlink", before_unlink):
        proposal.apply(root, proposal_id, dsn)


def test_transactions(dsn):
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        master = root / "meta/master_cv.yaml"
        master.parent.mkdir()
        original = (ROOT / "templates/master_cv.yaml.example").read_bytes()
        master.write_bytes(original)
        target = original.replace(b"Alex Example", b"Taylor Fixture")
        sid = digest(b"fixture")
        journal = root / "meta/career-db" / proposal.JOURNAL_NAME
        with psycopg.connect(dsn) as conn:
            conn.execute((HERE / "schema.sql").read_text())
            conn.execute("INSERT INTO career.intake_blob(sha256,size_bytes,raw_content,media_type,extraction_status) VALUES(%s,7,%s,'text/plain','ok')",(sid,b"fixture"))
            conn.execute("INSERT INTO career.intake_source(source_id,collection,relative_path,sha256) VALUES(%s,'fixture','test',%s)",(sid,sid))
            pid = proposal.stage(conn,root,target.decode(),[sid])["proposal_id"]
        for phase in ("before_commit", "after_commit"):
            code = ("import os; from pathlib import Path; from verify_recovery import interrupt; "
                    "interrupt(Path(os.environ['TEST_ROOT']),os.environ['TEST_PID'],"
                    "os.environ['TEST_DSN'],os.environ['TEST_PHASE'])")
            result = subprocess.run([sys.executable, "-c", code], cwd=HERE, timeout=60,
                                    env=dict(os.environ, TEST_ROOT=work, TEST_PID=pid,
                                             TEST_DSN=dsn, TEST_PHASE=phase))
            assert result.returncode == -signal.SIGKILL, result.returncode
            assert journal.is_file() and master.read_bytes() == target
            committed = phase == "after_commit"
            with psycopg.connect(dsn) as conn:
                status = conn.execute("SELECT status FROM career.profile_proposal WHERE proposal_id=%s",
                                      (pid,)).fetchone()[0]
                revision = conn.execute("SELECT original_yaml FROM career.revision WHERE revision_id=%s",
                                        (digest(target),)).fetchone()
            assert status == ("applied" if committed else "pending")
            assert revision == ((target,) if committed else None)
            assert proposal.recover_apply_journal(root, dsn)
            assert master.read_bytes() == (target if committed else original)
            assert not journal.exists() and not proposal.recover_apply_journal(root, dsn)
            print("PASS", phase, status, "recovery idempotent", flush=True)


def main():
    if len(sys.argv) not in (1,3):
        raise SystemExit("usage: verify_recovery.py [TRUSTED_DUMP MATCHING_MASTER]")
    if not __debug__:
        raise RuntimeError("Run acceptance checks with assertions enabled")
    context = docker("context", "show")
    endpoint = docker("context", "inspect", context, "--format", "{{.Endpoints.docker.Host}}")
    if not os.environ.get("DOCKER_HOST", endpoint).startswith("unix://"):
        raise RuntimeError("A local Docker socket is required")
    password = secrets.token_hex(24)
    cid = docker("run", "--pull=never", "-d", "--rm", "--tmpfs",
                 "/var/lib/postgresql/data:rw,size=512m", "-p", "127.0.0.1::5432",
                 "-e", "POSTGRES_PASSWORD", "-e", "POSTGRES_USER=fixture", IMAGE,
                 env=dict(os.environ, POSTGRES_PASSWORD=password))
    try:
        binding = docker("port", cid, "5432/tcp")
        if not binding.startswith("127.0.0.1:"):
            raise RuntimeError("Expected loopback only")
        port = int(binding.split(":")[-1])
        dsn = f"host=127.0.0.1 port={port} user=fixture dbname=fixture password={password} connect_timeout=3"
        for _ in range(60):
            try:
                with psycopg.connect(dsn):
                    break
            except psycopg.OperationalError:
                time.sleep(0.5)
        else:
            raise TimeoutError("Disposable database did not start")
        if len(sys.argv)>1:
            with Path(sys.argv[1]).open("rb") as dump:
                subprocess.run(["docker","exec","-i",cid,"pg_restore","--no-owner","--no-acl",
                                "--exit-on-error","-U","fixture","-d","fixture"],stdin=dump,check=True)
        test_transactions(dsn)
        if len(sys.argv)>1:
            from verify_store import rehearse
            rehearse(dsn,Path(sys.argv[2]).read_bytes())
    finally:
        docker("stop", "-t", "5", cid)


if __name__ == "__main__":
    main()
