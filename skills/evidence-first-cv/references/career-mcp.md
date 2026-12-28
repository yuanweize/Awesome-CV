# Career MCP integration

The AI agent is the CV writer; the MCP is its evidence retrieval interface.
Use this reference when Career MCP is connected, or when the owner asks for
folder-first onboarding. Do not rebuild indexes, scan unrelated repositories,
or run broad audits during a routine application.

## New user

1. Ask for one dedicated folder containing existing CVs, qualifications,
   transcripts, work/project evidence and optional media. The user need not
   classify every file or manually write YAML.
2. Run `./cv career onboard FOLDER` in the authorized project, and index automatically when a remote provider is configured; otherwise run
   `./cv career intake-index` after configuring inference. If inference is unavailable,
   preserve the intake and report pending items.
3. Call `career_status`, then list/read/search staged sources as needed.
   Sources are discovery, not verified claims. Do not treat the public template
   as biography. Obtain missing mandatory identity/education fields rather than
   inventing them.
4. Use `profile_template` as schema guidance. Construct a complete proposal
   with evidence IDs, atomic claims, status, scope, dates, eligibility and
   boundaries. Call `propose_profile` with the source IDs. Show the owner a
   concise factual review and proposed changes. Do not apply a proposal until
   the owner approves that exact proposal.
5. Apply the approved proposal using the documented CLI and index it. Keep
   original sources and version history. Do not recreate a profile for each JD.

## Routine job application

- Call `career_status` once. Split the exact JD into atomic requirements,
  including mandatory constraints, and send them to `job_context` once.
  Prefer global retrieval before selecting a Golden Pack; supply a role only
  when genuinely established.
- The result is a ranked candidate matrix, not a verified match. Determine
  direct / adjacent / gap / unknown from the actual statement, scope,
  verification status, ownership and boundaries. A similar word or a
  high similarity score is never proof of production experience.
- Use `get_claim` only for missing evidence details. Search discovery or
  intake only if additional evidence is material; never draft factual claims
  from those pools without the normal evidence intake and approval.
- Compare approved Packs after reviewing actual duties and evidence. Continue
  the existing application-manifest, cover-letter, privacy and PDF workflow.
- On a missing/stale index or unavailable endpoint, state the problem. Use
  the original validated workflow only as an explicit fallback. Never
  silently substitute a different vector model or reread the entire profile
  repeatedly.

## Deployment-aware inference

Read the private runtime configuration and owner deployment instructions, if present. In remote-only mode all inference is routed through the configured endpoints; do not download local weights, run local models, change provider/digest, or replace a missing remote service with an unapproved fallback. A routine application uses Career MCP, not direct model management APIs.

For an existing profile, stage a bounded update with `propose_update`, the
current base revision, complete changed claim and evidence records, and cited
intake source IDs. Review the returned before/after fields, source digests and
full proposal with the owner. Never apply without approval of that exact ID.
Changes to a source or revision require a fresh proposal and approval.
