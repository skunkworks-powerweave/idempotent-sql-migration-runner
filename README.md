# idempotent-sql-migration-runner

**A checksum-tracked, resume-on-failure SQL migration runner — over an injectable DB adapter.**

Point it at one or more directories of `*.sql` files and it applies them in lexicographic order against your database. Every applied file is recorded in a tracking table by **filename + SHA-256**, so the runner behaves correctly no matter how many times you run it:

- **Applies** new/pending files, recording the tracking row in the **same transaction** as the migration body (atomic — a file is never half-applied-and-marked).
- **Skips** files already applied with a matching checksum.
- **Aborts loudly** if an already-applied file's bytes changed — migrations are immutable; you add a new forward file, you don't edit a shipped one.
- **Resumes** after a partial failure: a failed file records a `success=FALSE` row and the run **halts** (later files may depend on it), so a re-run picks up exactly where it stopped.

The database connection is a small **injectable adapter** (`execute` / `fetchone` / `commit` / `rollback`), so the ordering, checksum, skip-if-applied, drift-abort, and resume logic is fully exercisable **in-process and offline** with the bundled in-memory fake. A real Postgres run uses the optional psycopg adapter.

## The moat

The defensible part is not "run some SQL" — it is the **safety contract around schema change**: a SHA-256 per file makes a shipped migration *immutable by detection* (a silent edit becomes a loud abort, not a re-run that diverges environments); recording the tracking row in the **same transaction** as the body makes "applied" and "recorded" inseparable; halting on the first failure makes the sequence **resumable** rather than leaving a database in an unknown partial state. That trio — immutability-by-checksum, atomic record, resume-on-halt — is what separates a migration *runner* from a migration *script*, and getting it wrong corrupts production schema in ways that are expensive to unwind. See [docs/MOAT.md](docs/MOAT.md).

## Install

```bash
pip install -e .                      # core, zero runtime dependencies
pip install -e ".[psycopg]"           # + the optional Postgres adapter
```

The core runner is pure standard library, Python 3.9+. `psycopg` is optional and only needed for the live-database adapter.

## Quickstart

```python
from pathlib import Path
from sql_migration_runner import MigrationRunner, InMemoryConnection

# Discover *.sql across one or more dirs, in apply order.
files = MigrationRunner.gather_files([
    (Path("db/migrations"), "migrations"),
    (Path("db/policies"), "policies"),
])

# In-memory adapter for tests; swap for the psycopg adapter in production.
runner = MigrationRunner(
    InMemoryConnection(),
    tracking_table="schema_migrations",   # YOUR tracking-table name
    idempotent_dirs={"policies"},         # dirs whose files use CREATE OR REPLACE
)

report = runner.run(files)                # or run(files, dry_run=True)
print(report.counts)                      # {'applied': 5, 'skipped': 0, ...}
if not report.ok:
    print("stopped on:", report.stopped_on.path.name, report.stopped_on.status)
```

Against a live database:

```python
from sql_migration_runner.psycopg_adapter import PsycopgConnection

with PsycopgConnection("postgresql://user:pass@host:5432/db") as conn:
    MigrationRunner(conn).run(files)
```

## What's here

- `MigrationRunner` — `gather_files`, `run`, `apply_one`, `ensure_tracking`, `mark_applied`
- `RunReport` / `FileResult` — structured outcome with per-file status + halt point
- `InMemoryConnection` — a transaction-aware fake so the logic is testable offline
- `psycopg_adapter.PsycopgConnection` — optional, degrade-open Postgres adapter
- `templates/000_migration_tracking.sql` — the bundled tracking-table DDL

Full reference: [docs/API.md](docs/API.md). How to wire it into your project: [docs/FORKING.md](docs/FORKING.md).

## License

MIT — see [LICENSE](LICENSE).

<!-- POWERWEAVE-SEO:START -->

---

## About Powerweave Skunkworks

**Powerweave Skunkworks** is the **AI R&D division** of [Powerweave Software Services](https://powerweave.com) — a rapid-innovation lab that turns real-world product feedback into working, reusable, open-source building blocks. Working in parallel to the main engineering backlog, a lean, cross-functional team of product and technology specialists (UX, data, software engineering, and AI) fast-tracks high-priority ideas into validated modules ready for full-scale build-out.

**`idempotent-sql-migration-runner`** is one such building block — a **de-domained, MIT-licensed, dependency-light** component extracted from Powerweave's internal R&D and engineered to be forked into any SaaS or enterprise product.

- 🧪 **Powerweave Skunkworks on GitHub** — https://github.com/skunkworks-powerweave
- 🌐 **Powerweave** — https://powerweave.com
- 💼 **Powerweave on LinkedIn** — https://www.linkedin.com/company/powerweave

## About Powerweave

[Powerweave Software Services Pvt. Ltd.](https://powerweave.com) is a digital-transformation company founded in 2001 and headquartered in Mumbai, India. With **25+ years of experience**, **1,700+ professionals**, and **350+ global customers**, Powerweave builds platforms, processes, and teams across **enterprise eCommerce, AI-powered procurement, Microsoft Dynamics ERP, business services, and sustainability** — with a strong focus on **cutting-edge AI automation** that streamlines workflows, reduces manual errors, and accelerates decision-making. Powerweave is **ISO 27001:2013** certified.

**Explore Powerweave**
- 🌐 Website — https://powerweave.com
- 💼 LinkedIn — https://www.linkedin.com/company/powerweave
- 𝕏 Twitter / X — https://twitter.com/powerweave
- ▶️ YouTube — https://www.youtube.com/channel/UCE1t_rg38z4n5BAg29PDZFA
- 📘 Facebook — https://www.facebook.com/PowerweaveSoftwareSolutions/
- 🛒 Enterprise eCommerce — https://www.powerweave.com/solutions/enterprise-ecommerce/
- 📦 AI-Powered Procurement — https://www.powerweave.com/solutions/procurement/
- 🧮 Microsoft Dynamics ERP — https://www.powerweave.com/solutions/microsoft-dynamics-erp/
- 🌱 Snowkap — Sustainability — https://www.snowkap.com/
- 🎨 Powerweave Studio — https://www.powerweavestudio.com/
- 🧑‍💼 About Us & Leadership — https://www.powerweave.com/about-us/
- 🚀 Careers — https://www.powerweave.com/careers/

## Maintainers — Powerweave Skunkworks

- [Rajesh Patel](https://www.linkedin.com/in/rajesh-patel-7ba1164/)
- [Tarun Bhasin](https://www.linkedin.com/in/tarun-bhasin/)
- [Ayadi Mishra](https://www.linkedin.com/in/ayadimishra-climate-adaptation-and-ecosystem-restoration/)
- [Rahil Naik](https://www.linkedin.com/in/rahil-naik-b32244349/)

---
<sub><b>Keywords:</b> migrations · sql · postgres · psycopg · schema · checksum · idempotent · database · Powerweave · Powerweave Skunkworks · AI R&D · open source · MIT · Python · forkable.</sub>

<!-- POWERWEAVE-SEO:END -->
