---
name: Bug report
about: Something is not working as documented or expected
description: Report a bug
title: "fix: "
labels: bug
---

**Describe the bug**
A clear description of what happened and what you expected.

**Component**
- [ ] Research benchmarks (`benchmarks/`, `prepare/`, `native/`)
- [ ] Cluster worker / agent (`cluster/`, `deploy/`)
- [ ] Telegram bot or admin console (`bot/`)
- [ ] Documentation
- [ ] Other: ___

**Environment**
- Device (e.g. Jetson Nano 4 GB, Orange Pi CM5, x86 workstation): ___
- OS / kernel / GPU stack: ___
- Commit hash (`git rev-parse HEAD`): ___
- Python / Rust / Docker versions: ___

**Steps to reproduce**
1. ___
2. ___

**Logs and evidence**
Paste `journalctl --user -u jetson-tts-bot --since "1 hour ago"` excerpts, the
benchmark JSON, or a minimal command line. Remove any tokens or passwords first.

**Additional context**
___
