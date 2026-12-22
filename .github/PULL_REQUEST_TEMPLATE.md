## Summary

<!-- What does this PR change and why? Link the issue it closes. -->

Closes #___

## Type of change

- [ ] Bug fix (`fix:`)
- [ ] New feature (`feat:`)
- [ ] Documentation (`docs:`)
- [ ] Refactor / tooling (`refactor:`, `chore:`)
- [ ] Benchmark or results evidence (`results:`)
- [ ] Other: ___

## Evidence

<!-- For behavior or performance changes: command run, device, commit, and links
     to JSON reports or audio under results/. See docs/rules/benchmarking.md. -->

## Checklist

- [ ] `pre-commit run --all-files` passes (or the CI equivalent)
- [ ] `PYTHONPATH=. python -m unittest discover -s tests` passes
- [ ] `cd bot && cargo fmt --check && cargo clippy --all-targets -- -D warnings` passes (bot changes)
- [ ] Docs updated (`docs/`, `README.md`, and `AGENTS.md`/skills if the workflow changed)
- [ ] No secrets, `.env` files, `.cache/`, `bot/data/` or `bot/target/` committed
- [ ] Model/voice license implications considered (docs/model-licenses.md)
