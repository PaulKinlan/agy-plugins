#!/usr/bin/env node
import {
  checkMessages,
  createDeviceLink,
  getStatus,
  listChannels,
  registerDiscord,
  registerEmail,
  registerTelegram,
  registerWebhook,
  sendReply,
  setupSession,
} from "./relay-core.mjs";

const [, , cmd = "status", ...args] = process.argv;

function out(obj) {
  process.stdout.write(`${JSON.stringify(obj, null, 2)}\n`);
}

async function main() {
  switch (cmd) {
    case "setup": {
      const force = args.includes("--force");
      const urlIdx = args.indexOf("--url");
      const agentIdx = args.indexOf("--agent");
      out(
        await setupSession({
          relayUrl: urlIdx !== -1 ? args[urlIdx + 1] : undefined,
          agentId: agentIdx !== -1 ? args[agentIdx + 1] : undefined,
          force,
        }),
      );
      return;
    }
    case "status":
      out(await getStatus());
      return;
    case "channels":
      out(await listChannels());
      return;
    case "register-webhook":
      out(await registerWebhook({ name: args[0] || "agy-webhook" }));
      return;
    case "register-telegram":
      out(await registerTelegram({ botToken: args[0], agentId: args[1] }));
      return;
    case "register-discord":
      out(await registerDiscord({ botToken: args[0], agentId: args[1] }));
      return;
    case "register-email":
      out(await registerEmail({ userEmail: args[0], agentId: args[1], channelName: args[2] }));
      return;
    case "check-messages": {
      const includeSeen = args.includes("--all");
      out(await checkMessages({ includeSeen }));
      return;
    }
    case "reply": {
      const [channelType, channelId, content, replyTo] = args;
      out(await sendReply({ channelType, channelId, content, replyTo }));
      return;
    }
    case "device-link":
      out(await createDeviceLink());
      return;
    default:
      process.stderr.write(
        "Usage: chaos-relay-cli.mjs <setup|status|channels|register-webhook [name]|register-telegram <token>|register-discord <token>|register-email <addr>|check-messages [--all]|reply <type> <channelId> <text> [replyTo]|device-link>\n",
      );
      process.exit(1);
  }
}

main().catch((err) => {
  process.stderr.write(`${err instanceof Error ? err.message : String(err)}\n`);
  process.exit(1);
});
