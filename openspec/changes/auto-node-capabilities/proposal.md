# Proposal: auto-detected node capabilities (enrollment rework)

## Why

Enrolling a node today requires the operator to know the role vocabulary
(`--roles tts,storage,transcode`), pre-approve those roles in an enrollment
ticket, and pick ports — while the system ALREADY probe-detects what actually
works on the node (engine load tests at startup, ffmpeg/encoder detection,
storage checks). The manual role dance is redundant and produces
misconfigured nodes (a node enrolled "tts" that cannot run any engine, or a
capable node enrolled without the roles it deserves). The user is right: the
process should be turn-up-and-go.

## What changes

1. **Agent auto-detects roles** at startup: `tts` when the Runtime probe
   loaded at least one TTS engine (or model dirs exist), `transcode` when
   ffmpeg + at least one hardware encoder are present, `storage` when a
   storage directory is configured and readable. The CLI `--roles` becomes an
   optional OVERRIDE (filter/force), default `auto`.
2. **Ticket approves the node, not roles**: enrollment tickets become
   single-use node tokens (no role list); the coordinator accepts the node's
   self-detected roles and stores them. The existing tickets table keeps its
   schema (roles column becomes an empty/`["*"]` convention or is ignored —
   migration-free: accept both, treat stored `[]`/`["*"]` as "any").
3. **Capabilities stay live**: the health payload remains the source of truth
   (engines, encoders, storage, platform from `cluster-platform-visibility`);
   the coordinator refreshes node rows from health; a node that loses its
   engines shows degraded, not broken.
4. **UI**: the nodes page groups capabilities as auto-detected chips
   (engines, transcode formats, storage, platform badge) with an
   "auto-detected" marker; the enroll dialog shrinks to "create token → run
   command", showing the command with the detected defaults.
5. **Docs**: rewrite the enrollment section (docs/architecture.md +
   deploy docs) around the zero-config flow.

## Non-Goals

- No auto-join without any token (a token stays required — security
  boundary); only the role pre-approval is removed.
- No cross-node capability negotiation changes (routing stays as is).
- No changes to the health/telemetry payload schema beyond what
  `cluster-platform-visibility` already adds.

## Risks

- Old agents (which send explicit roles) must keep working during the
  transition — the coordinator accepts both (explicit roles validated against
  the ticket as today when the ticket carries a list; auto when it carries
  `["*"]`/empty).
- A node lying about capabilities is corrected by the live health probes
  (routing already uses health, not the stored roles).
