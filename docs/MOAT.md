# The moat: schema change as a safety contract, not a script

## The problem

"Run the migrations" sounds trivial until it isn't. The failure modes are quiet and expensive:

- Someone **edits an already-shipped migration** to "fix" it. It re-runs in CI but not in production (or vice-versa), and now two environments have *different* schemas that both claim to be at the same version.
- A migration **fails halfway** through a multi-file deploy and the tooling either re-runs everything (re-applying the ones that succeeded) or marches on to files that depended on the failed one.
- A file gets **marked applied but the body didn't actually commit** (or the reverse), so the tracking table lies.

Each of these corrupts schema state in a way that is hard to diagnose after the fact, because the evidence — "what actually ran, against this exact database, with these exact bytes" — was never captured.

## The structural advantage

This runner turns schema change into a **checksummed, atomic, resumable contract**:

- **Immutability by detection.** Every file is recorded with its SHA-256. A successfully-applied file whose bytes later change is a *loud abort*, not a silent re-run — so a shipped migration is effectively immutable, and divergent environments are caught at apply time instead of in an incident.
- **Atomic "applied = recorded".** The tracking row is inserted in the **same transaction** as the migration body and committed together. There is no window where one is true and the other isn't.
- **Resume, not retry-everything.** A failure records a `success=FALSE` row and **halts** the run. Files after it never execute (they may depend on it), and a re-run skips the already-applied prefix and continues from the failed file. The database is never left in an unknown partial state.
- **Idempotent by design.** Files already applied with a matching checksum are skipped, so running the same set twice is a no-op — the property that makes the tool safe to wire into every deploy.

## Why it is hard to retrofit

These guarantees have to hold *at the moment of apply* — you cannot reconstruct "did the body and the tracking row commit together?" after the fact, and you cannot recover the original bytes of a migration someone has since edited. Teams that bolt tracking on later end up with a table that records *that* something ran but not *what* (no checksum), or that records files independently of whether their bodies committed (no atomicity), or that has no notion of a halt point (no clean resume). Adopting checksum + atomic-record + resume as a primitive means every deploy is born with a trustworthy, replayable history — for the cost of a ~300-line, zero-dependency core.

## Where it pays off most

Any system where schema is deployed repeatedly to multiple environments and a partial or divergent apply is costly: multi-tenant databases, CI/CD pipelines that apply migrations on every push, blue/green deploys, and anywhere an auditor or an incident review needs to answer "exactly which schema changes have run against this database, and were any of them edited after the fact?"
