"""Private restore acceptance. Called only by verify_recovery in a new container."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import psycopg
import yaml
from profile_store import migrate_copy, head, require_current, advance, export_copy
from profile_proposal import apply, stage, stage_delta
from import_profile import digest, import_corpus
from retrieve import index


def refuses(fn, *args):
    try:
        fn(*args)
    except (ValueError, RuntimeError):
        return
    raise AssertionError("Expected refusal")


def rehearse(dsn, raw):
    sources = [digest(b"fixture")]
    with TemporaryDirectory() as work:
        roots = [Path(work)/name for name in ("left", "right")]
        for root in roots:
            (root/"meta").mkdir(parents=True)
            (root/"meta/master_cv.yaml").write_bytes(raw)
        master = roots[0]/"meta/master_cv.yaml"
        with psycopg.connect(dsn) as c:
            base = migrate_copy(c, raw)
            assert migrate_copy(c, raw) == base
            model, size = c.execute("""SELECT model_fingerprint,count(*) FROM career.claim_embedding
                WHERE revision_id=%s GROUP BY model_fingerprint ORDER BY count(*) DESC LIMIT 1""",
                (base[0],)).fetchone()
            ids = [stage(c, root, raw.decode()+f"\n# fixture {n}\n", sources)["proposal_id"]
                   for n,root in enumerate(roots)]
            claim = next(x for x in yaml.safe_load(raw)["claim_registry"]
                         if x["cv_eligible"] and x["status"] in {"verified","self_reported"})
            refuses(stage_delta,c,roots[0],base[0],[claim,claim],[],sources)
            claim["statement"] += " Fixture only."
            delta = stage_delta(c,roots[0],base[0],[claim],[],sources)
            assert delta["summary"]["changed_claims"] == [claim["id"]]
            assert master.read_bytes() == raw and head(c)==base
        print("PASS restore, exact projection, delta preview and migration replay",flush=True)

        def compete(pair):
            try:
                return apply(*pair,dsn)
            except ValueError as exc:
                assert "generation" in str(exc)
        with ThreadPoolExecutor(2) as pool:
            wins = list(filter(None,pool.map(compete,zip(roots,ids))))
        assert len(wins)==1 and master.read_bytes()==raw
        with psycopg.connect(dsn) as c:
            current = head(c)
            assert current==wins[0]["head"] and current[1]==1
            refuses(require_current,c,base[0])
            refuses(import_corpus,roots[0],dsn,c)
            assert export_copy(c,roots[0],base[0])==current
            reused = index(c, roots[0], SimpleNamespace(fingerprint=model,identity={}))
            assert reused["new"]==0 and reused["reused"]==size
            print("PASS single winner, stale read/import blocked, vector reuse",size,flush=True)
            reverted = advance(c,current,base[0])
        with psycopg.connect(dsn) as c:
            assert export_copy(c,roots[0],current[0])==reverted==(base[0],2)
            assert master.read_bytes()==raw
        refuses(apply,roots[0],delta["proposal_id"],dsn)
        print("PASS byte-exact rollback and stale generation refusal",flush=True)

        # Exercise one changed input without sending a modified profile to any provider.
        with psycopg.connect(dsn) as c:
            pid = stage_delta(c,roots[0],base[0],[claim],[],sources)["proposal_id"]
            c.execute("UPDATE career.intake_source SET review_status='excluded' WHERE source_id=%s",
                      (sources[0],))
        refuses(apply,roots[0],pid,dsn)
        with psycopg.connect(dsn) as c:
            assert head(c)==reverted
            c.execute("UPDATE career.intake_source SET review_status='reviewed' WHERE source_id=%s",
                      (sources[0],))
        applied = apply(roots[0],pid,dsn)
        assert master.read_bytes()==raw
        with psycopg.connect(dsn) as c:
            latest = export_copy(c,roots[0],base[0])
            assert latest==applied["head"] and latest[1]==3
            assert yaml.safe_load(master.read_bytes())["claim_registry"] != yaml.safe_load(raw)["claim_registry"]
            dim = c.execute("SELECT dimension FROM career.claim_embedding WHERE revision_id=%s "
                            "AND model_fingerprint=%s LIMIT 1",(base[0],model)).fetchone()[0]
            def stub(texts):
                assert len(texts)==1 and "Fixture only." in texts[0]
                return [[1.0]+[0.0]*(dim-1)]
            counts = index(c, roots[0], SimpleNamespace(fingerprint=model,identity={},encode=stub))
            assert counts["new"]==1 and counts["reused"]==size-1
            advance(c,latest,base[0])
        with psycopg.connect(dsn) as c:
            assert export_copy(c,roots[0],latest[0])==(base[0],4)
            assert master.read_bytes()==raw
        print("PASS excluded source, single changed input (stub), reused",size-1,"rollback",flush=True)
