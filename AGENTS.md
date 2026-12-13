# Working in this repository

Read [.claude/CLAUDE.md](.claude/CLAUDE.md) for the repository contract, then the
README of the service you will change. These instructions apply to humans and
agents using any editor; `.claude/` is not required to run the checks.

- [Codebase guide](docs/CODEBASE_GUIDE.md): naming, layers, patterns, examples, and how to verify a feature.
- [Service map](services/README.md): find the process that owns a behavior.
- [Shared code](shared/README.md): existing infrastructure and provider interfaces to reuse.
- [Contracts](docs/CONTRACTS.md): events, routes, migrations, and tenant/transaction rules.
- [Guide assessment](docs/REPOSITORY_GUIDE_REVIEW.md): what was applied from the supplied engineering guide and what remains.

Install `requirements-dev.txt`, then run `python scripts/verify_repository.py`.
Report skipped tests and checks you could not run. Never claim that static
checks or passing unit tests prove every production behavior.
