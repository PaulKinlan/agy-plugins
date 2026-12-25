# chaos-relay

Zero-dependency Antigravity MCP plugin and CLI connecting `agy` to a [CHAOS](https://github.com/PaulKinlan/chaos) relay server (`https://chaos-relay.com`) for inbound webhooks, Telegram, Discord, and email.

## Components

- `mcp_config.json` — Launches the local stdio MCP server (`scripts/mcp-server.mjs`) exposing 10 `relay_*` tools.
- `scripts/relay-core.mjs` — ECDSA P-256 (`ES256`) request signing, `0600` config/state storage, cursor & de-dup handling, and untrusted message fencing.
- `scripts/chaos-relay-cli.mjs` — Direct CLI wrapper (`setup`, `status`, `channels`, `register-webhook`, `check-messages`, `reply`, `device-link`).
- `skills/chaos-relay/SKILL.md` — Agent skill for using the relay bridge safely.

## Quick start

```bash
node ~/.gemini/config/plugins/chaos-relay/scripts/chaos-relay-cli.mjs setup
node ~/.gemini/config/plugins/chaos-relay/scripts/chaos-relay-cli.mjs register-webhook my-webhook
node ~/.gemini/config/plugins/chaos-relay/scripts/chaos-relay-cli.mjs check-messages
```
