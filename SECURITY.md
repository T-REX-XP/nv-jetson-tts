# Security Policy

## Supported Versions

Security fixes are applied to the `main` branch. We do not maintain release
branches for this research service; please run the latest commit.

| Version | Supported |
| --- | --- |
| latest `main` | ✅ |
| older commits | ❌ |

## Reporting a Vulnerability

Please **do not** open a public issue for security vulnerabilities.

Use [GitHub's private vulnerability reporting](https://github.com/T-REX-XP/nv-jetson-tts/security/advisories/new)
for this repository. If you cannot use that, open an issue titled
`SECURITY: <short description>` with no exploit details and a maintainer will
contact you through a private channel.

Please include:

- A description of the vulnerability and its impact
- Steps to reproduce, or a proof of concept
- Affected components (web console, HTTP API, Telegram bot, cluster agent,
  worker service, benchmark tooling)
- Any suggested mitigation

We aim to acknowledge reports within 72 hours and to keep you informed about
fix progress. We kindly ask for a 90-day coordinated disclosure window before
public disclosure.

## Security scope and known boundaries

This project runs a self-hosted speech service on a trusted private network.
Please read this section before exposing it anywhere else.

- **Never commit secrets.** Telegram tokens, admin passwords, node enrollment
  invitations and worker tokens live only in `*.env` files (git-ignored) or
  the protected service environment (`~/.config/jetson-tts-bot.env`,
  `/etc/jetson-tts-cm5.env`). `.gitignore` and `.dockerignore` exclude them.
- **Admin console exposure.** The web console binds to `0.0.0.0:8098` with HTTP
  Basic authentication by default. Keep it on a trusted LAN, or put it behind
  HTTPS/VPN. All mutation requests additionally require a custom same-origin
  header (`X-TTS-Admin`).
- **Cluster traffic.** Worker ↔ coordinator communication uses bearer tokens
  and HMAC-challenge enrollment. Keep the worker, coordinator, discovery
  (UDP 8100) and exporter ports on a trusted private network.
- **URL extraction.** The bot's article fetcher resolves and pins DNS,
  rejects public-network redirects, caps downloads at 3 MiB and applies a
  20 s deadline, so it cannot be used as an SSRF proxy from outside the
  service. Report any bypass as a vulnerability.
- **Untrusted input.** Telegram text, uploaded documents and book files are
  untrusted: the queue, per-user and daily character limits, archive bounds and
  import size caps exist to keep one user from exhausting the 4 GB board.
- **Model provenance.** Some upstream voice models were published without their
  owners' consent (see [docs/model-licenses.md](docs/model-licenses.md)). Do not
  distribute synthesized audio from those voices commercially, and respect the
  upstream licenses (OpenRAIL-M and others) of every downloaded model.
- **Benchmark artifacts.** Files under `results/` and `bot/smoke-results/` are
  generated evidence, not executable code. Do not run media files from the
  repository without inspecting them first.

## Secrets rotation

If a token or password may have leaked:

1. Revoke it at the source (BotFather, your coordinator, the node invitation).
2. Replace the value in the protected env file only — never in git history
   without also rewriting it (`git filter-repo`) and rotating every clone.
3. Restart the affected service and verify with `systemctl --user status` /
   `journalctl`.
