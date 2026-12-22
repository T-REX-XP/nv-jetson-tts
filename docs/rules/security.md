# Rules: security

Full policy: [SECURITY.md](../../SECURITY.md). The working rules:

1. **Never commit secrets.** `*.env`, `node.env`, `master.env`,
   `~/.config/jetson-tts-bot.env`, `/etc/jetson-tts-cm5.env`, tokens,
   passwords and enrollment invitations are git-ignored and docker-ignored.
   If one leaks, rotate it at the source and rewrite history deliberately.
2. **Mutation endpoints stay protected.** Admin routes require Basic auth plus
   the `X-TTS-Admin` same-origin header; worker endpoints require the bearer
   token and coordinator IP allow-listing. Don't weaken these for convenience.
3. **Untrusted input is bounded.** Telegram text, documents, URLs and book
   imports go through character limits, per-user/daily quotas, archive and
   size caps, DNS pinning and redirect checks in the URL fetcher (3 MiB / 20 s).
   Keep those bounds when touching ingestion code; report bypasses as
   vulnerabilities, not bugs.
4. **Keep the service off the public internet.** Default binds are LAN-only
   or host-network on a trusted private network; document TLS/VPN when
   exposing beyond it.
5. **Dependencies are pinned.** Model/runtime downloads are pinned by revision
   and (for `librknnrt.so`) sha256; add the same pinning to new downloads.
6. **Report privately.** Use GitHub Security Advisories; never a public
   issue for a vulnerability.
