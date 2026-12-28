CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA IF NOT EXISTS career;
CREATE TABLE IF NOT EXISTS career.revision (
    revision_id text PRIMARY KEY CHECK (length(revision_id) = 64),
    schema_version text NOT NULL,
    original_yaml bytea NOT NULL,
    profile jsonb NOT NULL,
    imported_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS career.claim (
    revision_id text NOT NULL REFERENCES career.revision,
    claim_id text NOT NULL,
    status text NOT NULL,
    cv_eligible boolean NOT NULL,
    subject text NOT NULL,
    statement text NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (revision_id, claim_id)
);
CREATE TABLE IF NOT EXISTS career.evidence (
    revision_id text NOT NULL REFERENCES career.revision,
    evidence_id text NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (revision_id, evidence_id)
);
CREATE TABLE IF NOT EXISTS career.role_family (
    revision_id text NOT NULL REFERENCES career.revision,
    role_id text NOT NULL,
    payload jsonb NOT NULL,
    PRIMARY KEY (revision_id, role_id)
);
CREATE TABLE IF NOT EXISTS career.claim_evidence (
    revision_id text NOT NULL,
    claim_id text NOT NULL,
    evidence_id text NOT NULL,
    PRIMARY KEY (revision_id, claim_id, evidence_id),
    FOREIGN KEY (revision_id, claim_id) REFERENCES career.claim,
    FOREIGN KEY (revision_id, evidence_id) REFERENCES career.evidence
);
CREATE TABLE IF NOT EXISTS career.claim_role (
    revision_id text NOT NULL,
    claim_id text NOT NULL,
    role_id text NOT NULL,
    PRIMARY KEY (revision_id, claim_id, role_id),
    FOREIGN KEY (revision_id, claim_id) REFERENCES career.claim,
    FOREIGN KEY (revision_id, role_id) REFERENCES career.role_family
);
CREATE TABLE IF NOT EXISTS career.asset (
    path text NOT NULL,
    sha256 text NOT NULL CHECK (length(sha256) = 64),
    byte_size bigint NOT NULL CHECK (byte_size >= 0),
    category text NOT NULL,
    raw_content bytea,
    imported_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (path, sha256)
);
CREATE TABLE IF NOT EXISTS career.import_run (
    corpus_id text PRIMARY KEY CHECK (length(corpus_id) = 64),
    revision_id text NOT NULL REFERENCES career.revision,
    imported_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS career.import_asset (
    corpus_id text NOT NULL REFERENCES career.import_run,
    path text NOT NULL,
    sha256 text NOT NULL,
    PRIMARY KEY (corpus_id, path),
    FOREIGN KEY (path, sha256) REFERENCES career.asset
);
CREATE TABLE IF NOT EXISTS career.claim_embedding (
    revision_id text NOT NULL,
    claim_id text NOT NULL,
    model_fingerprint text NOT NULL,
    input_sha256 text NOT NULL,
    dimension integer NOT NULL CHECK (dimension > 0),
    embedding vector NOT NULL,
    PRIMARY KEY (revision_id, claim_id, model_fingerprint, input_sha256),
    FOREIGN KEY (revision_id, claim_id) REFERENCES career.claim,
    CHECK (vector_dims(embedding) = dimension)
);
CREATE INDEX IF NOT EXISTS claim_text_fts ON career.claim
USING gin (to_tsvector('simple', subject || ' ' || statement));
CREATE TABLE IF NOT EXISTS career.asset_chunk (
    path text NOT NULL,
    sha256 text NOT NULL,
    chunk_version text NOT NULL,
    chunk_no integer NOT NULL CHECK (chunk_no >= 0),
    content text NOT NULL,
    input_sha256 text NOT NULL,
    PRIMARY KEY (path,sha256,chunk_version,chunk_no),
    FOREIGN KEY (path,sha256) REFERENCES career.asset
);
CREATE TABLE IF NOT EXISTS career.asset_embedding (
    path text NOT NULL,
    sha256 text NOT NULL,
    chunk_version text NOT NULL,
    chunk_no integer NOT NULL,
    model_fingerprint text NOT NULL,
    dimension integer NOT NULL CHECK (dimension > 0),
    embedding vector NOT NULL,
    PRIMARY KEY (path,sha256,chunk_version,chunk_no,model_fingerprint),
    FOREIGN KEY (path,sha256,chunk_version,chunk_no) REFERENCES career.asset_chunk,
    CHECK (vector_dims(embedding)=dimension)
);
-- Intake is independent of the approved profile. A new user need not edit a YAML file.
CREATE TABLE IF NOT EXISTS career.intake_blob (
    sha256 text PRIMARY KEY CHECK(length(sha256)=64),
    size_bytes bigint NOT NULL CHECK(size_bytes>=0),
    raw_content bytea NOT NULL,
    media_type text NOT NULL,
    extracted_text text,
    extraction_status text NOT NULL,
    extraction_detail text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK(octet_length(raw_content)=size_bytes)
);
CREATE TABLE IF NOT EXISTS career.intake_source (
    source_id text PRIMARY KEY CHECK(length(source_id)=64),
    collection text NOT NULL,
    relative_path text NOT NULL,
    sha256 text NOT NULL REFERENCES career.intake_blob,
    discovered_at timestamptz NOT NULL DEFAULT now(),
    review_status text NOT NULL DEFAULT 'discovery_only'
        CHECK(review_status IN ('discovery_only','reviewed','excluded'))
);
CREATE TABLE IF NOT EXISTS career.intake_embedding (
    sha256 text NOT NULL REFERENCES career.intake_blob,
    representation text NOT NULL,
    chunk_no integer NOT NULL CHECK(chunk_no>=0),
    model_fingerprint text NOT NULL,
    input_sha256 text NOT NULL,
    dimension integer NOT NULL CHECK(dimension>0),
    embedding vector NOT NULL,
    excerpt text,
    PRIMARY KEY(sha256,representation,chunk_no,model_fingerprint),
    CHECK(vector_dims(embedding)=dimension)
);
CREATE TABLE IF NOT EXISTS career.profile_proposal (
    proposal_id text PRIMARY KEY CHECK(length(proposal_id)=64),
    base_revision text NOT NULL CHECK(length(base_revision)=64),
    proposed_yaml bytea NOT NULL,
    source_ids jsonb NOT NULL,
    summary jsonb NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','applied','rejected')),
    created_at timestamptz NOT NULL DEFAULT now()
);
