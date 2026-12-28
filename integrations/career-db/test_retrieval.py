from __future__ import annotations
import math
import errno
import os
import urllib.error
import unittest
from unittest.mock import patch
from contextlib import AbstractContextManager
from pathlib import Path
import yaml
from retrieve import bm25, fuse, terms, vec_literal, fuse_reranked
from discovery import split_text
from import_profile import ROOT, serializable, digest
from generate_ai_context import build_context
from remote_encoder import request_json
from status import database_readiness, provider_probe, verified_indexes, check_active_index
import profile_proposal

class _Response:
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def read(self):return b'{"ok":true}'

class _FlakyOpener:
    def __init__(self):self.calls=0
    def open(self,request,timeout):
        self.calls+=1
        if self.calls<3:raise urllib.error.URLError(ConnectionRefusedError(errno.ECONNREFUSED,"tunnel restarting"))
        return _Response()

class _ProposalCursor(AbstractContextManager):
    def __init__(self,connection):self.connection=connection;self.rowcount=1
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def execute(self,sql,params):
        if sql.startswith("SELECT base_revision"):
            self.connection.selects+=1
        elif sql.startswith("UPDATE career.profile_proposal"):
            self.rowcount=self.connection.update_rowcount
            self.connection.updates+=1
    def fetchone(self):return self.connection.proposal

class _ProposalConnection(AbstractContextManager):
    def __init__(self,proposal,update_rowcount=1):
        self.proposal=proposal;self.update_rowcount=update_rowcount
        self.selects=0;self.updates=0;self.committed=False;self.rolled_back=False
        self.commit_count=0;self.rollback_count=0
    def __enter__(self):return self
    def __exit__(self,exc_type,*args):
        self.rolled_back=exc_type is not None
        self.committed=exc_type is None
        self.rollback_count+=int(exc_type is not None)
        self.commit_count+=int(exc_type is None)
        return False
    def execute(self,sql,*params):
        from unittest.mock import Mock
        response = Mock()
        response.fetchone.return_value = (None,)
        response.fetchall.return_value = [("s","h")]
        return response
    def cursor(self):return _ProposalCursor(self)

class RetrievalTests(unittest.TestCase):
    def test_stale_and_ineligible_vectors_do_not_complete_the_index(self):
        rows=[("m",8,"a","current"),("m",8,"a","older"),("m",8,"b","stale"),("m",8,"x","other")]
        indexes=verified_indexes({"a":"current","b":"expected"},rows)
        self.assertEqual(indexes,[{"fingerprint":"m","dimension":8,"count":1}])
        self.assertEqual(database_readiness(("v",),3,2,indexes)["state"],"degraded")

    def test_complete_wrong_model_cannot_mask_active_model_mismatch(self):
        db={"state":"ready","issues":[],"eligible":2,"indexes":[{"fingerprint":"a","count":2}]}
        check_active_index(db,{"fingerprint":"a"})
        self.assertEqual(db["state"],"ready")
        check_active_index(db,{"fingerprint":"b"})
        self.assertEqual(db["state"],"degraded")

    def test_profile_proposal_import_and_state_share_one_transaction(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);master=root/"meta/master_cv.yaml";master.parent.mkdir()
            previous=b"approved profile\n";proposed=b"proposed profile\n"
            master.write_bytes(previous)
            conn=_ProposalConnection((digest(previous),proposed,"pending",["s"],{"source_hashes":{"s":"h"}}))
            with patch.object(profile_proposal,"connect",return_value=conn), \
                 patch.object(profile_proposal,"validated"), \
                 patch.object(profile_proposal,"import_corpus",return_value={"revision":"new"}) as imported:
                proposal_id=profile_proposal.identity(previous,proposed,{"s":"h"},None)
                result=profile_proposal.apply(root,proposal_id)
            self.assertEqual(1,conn.selects)
            self.assertEqual(1,conn.updates)
            self.assertTrue(conn.committed)
            self.assertEqual(proposed,master.read_bytes())
            self.assertEqual(conn,imported.call_args.kwargs["connection"])
            self.assertEqual(proposal_id,result["applied"])

    def test_profile_proposal_restores_yaml_when_database_transaction_fails(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);master=root/"meta/master_cv.yaml";master.parent.mkdir()
            previous=b"approved profile\n";proposed=b"proposed profile\n"
            master.write_bytes(previous)
            conn=_ProposalConnection((digest(previous),proposed,"pending",["s"],{"source_hashes":{"s":"h"}}),update_rowcount=0)
            with patch.object(profile_proposal,"connect",return_value=conn), \
                 patch.object(profile_proposal,"validated"), \
                 patch.object(profile_proposal,"import_corpus",return_value={"revision":"new"}):
                with self.assertRaisesRegex(RuntimeError,"Proposal state changed"):
                    profile_proposal.apply(root,profile_proposal.identity(previous,proposed,{"s":"h"},None))
            self.assertEqual(1,conn.rollback_count)
            self.assertEqual(previous,master.read_bytes())

    def test_interrupted_profile_apply_recovers_from_durable_journal(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);private=root/"meta/career-db";private.mkdir(parents=True)
            master=root/"meta/master_cv.yaml"
            previous=b"approved profile\n";proposed=b"proposed profile\n"
            master.write_bytes(proposed)
            base=digest(previous);target=digest(proposed);proposal_id=profile_proposal.identity(previous,proposed,{"s":"h"},None)
            (private/f"profile-before-{base}.yaml").write_bytes(previous)
            journal=private/profile_proposal.JOURNAL_NAME
            journal.write_text(json.dumps({"proposal_id":proposal_id,"base_revision":base,"target_revision":target}))
            conn=_ProposalConnection((base,proposed,"pending"))
            with patch.object(profile_proposal,"connect",return_value=conn):
                self.assertTrue(profile_proposal.recover_apply_journal(root))
            self.assertEqual(previous,master.read_bytes())
            self.assertFalse(journal.exists())

            master.write_bytes(proposed)
            journal.write_text(json.dumps({"proposal_id":proposal_id,"base_revision":base,"target_revision":target}))
            committed=_ProposalConnection((base,proposed,"applied"))
            with patch.object(profile_proposal,"connect",return_value=committed):
                self.assertTrue(profile_proposal.recover_apply_journal(root))
            self.assertEqual(proposed,master.read_bytes())
            self.assertFalse(journal.exists())

    def test_provider_probe_does_not_corrupt_errors_without_endpoint_env(self):
        def fail():
            raise RuntimeError("worker unavailable")
        with patch.dict(os.environ, {}, clear=True):
            result=provider_probe("embedding",fail,True)
        self.assertEqual("unavailable",result["state"])
        self.assertEqual("worker unavailable",result["detail"])
    def test_provider_probe_redacts_configured_endpoint(self):
        def fail():
            raise RuntimeError("failed https://worker.example/private")
        with patch.dict(os.environ,{"CAREER_EMBEDDING_URL":"https://worker.example/private"},clear=True):
            result=provider_probe("embedding",fail,True)
        self.assertNotIn("worker.example",result["detail"])
        self.assertIn("[embedding endpoint]",result["detail"])
    def test_database_readiness_requires_vector_extension_and_complete_index(self):
        ready=database_readiness(("0.8.7",),109,105,[{"count":105}])
        self.assertEqual("ready",ready["state"])
        self.assertEqual("degraded",database_readiness(None,109,105,[{"count":105}])["state"])
        partial=database_readiness(("0.8.7",),109,105,[{"count":104}])
        self.assertEqual("degraded",partial["state"])
        self.assertIn("no complete vector index exists for eligible claims",partial["issues"])
        self.assertEqual("degraded",database_readiness(("0.8.7",),0,0,[])["state"])
    def test_remote_request_recovers_from_brief_tunnel_restart(self):
        opener=_FlakyOpener()
        result=request_json(opener,"http://127.0.0.1:1","/health",timeout=0.01)
        self.assertEqual({"ok":True},result)
        self.assertEqual(3,opener.calls)
    def test_remote_request_stops_after_bounded_transient_retries(self):
        class UnavailableOpener:
            calls=0
            def open(self,request,timeout):
                self.calls+=1
                raise urllib.error.URLError(ConnectionRefusedError(errno.ECONNREFUSED,"offline"))
        opener=UnavailableOpener()
        with self.assertRaisesRegex(RuntimeError,"after 3 connection attempts"):
            request_json(opener,"http://127.0.0.1:1","/health",timeout=0.01)
        self.assertEqual(3,opener.calls)
    def test_remote_request_does_not_retry_nontransient_url_error(self):
        class InvalidCertificateOpener:
            calls=0
            def open(self,request,timeout):
                self.calls+=1
                raise urllib.error.URLError("certificate verification failed")
        opener=InvalidCertificateOpener()
        with self.assertRaises(urllib.error.URLError):
            request_json(opener,"https://worker.invalid","/health",timeout=0.01)
        self.assertEqual(1,opener.calls)
    def test_proposal_identity_binds_source_bytes_and_generation(self):
        def proposal(sha, generation):
            return profile_proposal.identity(b"base", b"proposal", {"source": sha}, ("base", generation))
        self.assertNotEqual(proposal("a",0),proposal("a",2))
        self.assertNotEqual(proposal("a",0),proposal("b",0))

    def test_historical_evidence_cannot_be_removed(self):
        base={"claim_registry":[],"evidence_registry":[{"id":"retained"}]}
        with self.assertRaisesRegex(ValueError,"historical evidence"):
            profile_proposal.summary(base,dict(base,evidence_registry=[]))

    def test_holdout_negatives_have_no_positive_metrics(self):
        from benchmark import scores
        self.assertIsNone(scores(["a"],set()))
        self.assertEqual(scores(["x","a"],{"a","b"})["recall"],0.5)

    def test_exact_technical_terms(self):
        docs={"a":"PLC ABB robot EtherCAT", "b":"Software unit testing"}
        self.assertEqual("a",bm25("ABB PLC",docs)[0][0])
        self.assertEqual([],bm25("nonexistent",docs))
    def test_czech_and_chinese_terms(self):
        self.assertIn("průmyslových",terms("Průmyslových robotů"))
        self.assertIn("机器人"[:2],terms("工业机器人"))
    def test_rrf_combines_rankings(self):
        rank=fuse([("a",0.9),("b",0.8)],[("b",10),("c",1)])
        self.assertEqual("b",rank[0][0])
    def test_cross_encoder_fusion(self):
        a=[{"claim_id":"a","score":0.1},{"claim_id":"b","score":0.05}]
        b=[{"claim_id":"b","reranker_score":3},{"claim_id":"a","reranker_score":2}]
        rows=fuse_reranked(a,b)
        self.assertEqual({"a","b"},{r["claim_id"] for r in rows})
        self.assertTrue(all("final_rank_fusion" in r for r in rows))
    def test_chunking_is_bounded_and_preserves_end(self):
        text="a"*3000+"END"
        parts=split_text(text)
        self.assertTrue(all(len(p)<=1400 for p in parts))
        self.assertTrue(parts[-1].endswith("END"))
    def test_vector_validation(self):
        self.assertEqual("[1,2]",vec_literal([1,2]))
        for v in ([],[0,0],[math.nan],[math.inf]):
            with self.assertRaises(ValueError):vec_literal(v)
    def test_semantic_order_cannot_bypass_ineligible_claim(self):
        data=yaml.safe_load((ROOT/"templates/master_cv.yaml.example").read_text())
        candidate=data["claim_registry"][0]
        candidate["cv_eligible"]=False
        context=build_context(data,"Test fixture job",None,20,False,False,20,retrieval_order=[candidate["id"]])
        allowed=context.split("## Allowed atomic claims",1)[1].split("## Adjacent differentiator review pool",1)[0]
        self.assertNotIn("| `"+candidate["id"]+"` |",allowed)
    def test_empty_semantic_order_does_not_restore_all_legacy_claims(self):
        data=yaml.safe_load((ROOT/"templates/master_cv.yaml.example").read_text())
        ctx=build_context(data,"Test fixture job",None,20,False,False,20,retrieval_order=[])
        self.assertIn("No eligible claims matched",ctx)

if __name__=="__main__":
    unittest.main()
