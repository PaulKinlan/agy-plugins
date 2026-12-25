#!/usr/bin/env node
import readline from "node:readline";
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

const TOOLS = [
  {
    name: "relay_setup",
    description: "Generate an ECDSA P-256 identity and register (or reuse) a CHAOS relay session at ~/.config/chaos-relay/agy.json.",
    inputSchema: {
      type: "object",
      properties: {
        relayUrl: { type: "string", description: "Relay base URL (default: https://chaos-relay.com)." },
        agentId: { type: "string", description: "Connection label (default: agy)." },
        force: { type: "boolean", description: "Re-register a new identity even if one already exists." },
      },
    },
  },
  {
    name: "relay_status",
    description: "Show local CHAOS relay config path, identity status, relay health, and registered channels.",
    inputSchema: { type: "object", properties: {} },
  },
  {
    name: "relay_list_channels",
    description: "List channels registered on this CHAOS relay identity.",
    inputSchema: { type: "object", properties: {} },
  },
  {
    name: "relay_register_webhook",
    description: "Register an inbound-only webhook URL on the CHAOS relay (supports Fabric challenge handshakes).",
    inputSchema: {
      type: "object",
      properties: {
        name: { type: "string", description: "Human-friendly webhook channel name." },
      },
    },
  },
  {
    name: "relay_register_telegram",
    description: "Register a Telegram bot channel and return its pairing code.",
    inputSchema: {
      type: "object",
      properties: {
        botToken: { type: "string", description: "Telegram bot token from @BotFather." },
        agentId: { type: "string", description: "Optional connection label." },
      },
      required: ["botToken"],
    },
  },
  {
    name: "relay_register_discord",
    description: "Register a Discord bot channel and return its pairing code.",
    inputSchema: {
      type: "object",
      properties: {
        botToken: { type: "string", description: "Discord bot token." },
        agentId: { type: "string", description: "Optional connection label." },
      },
      required: ["botToken"],
    },
  },
  {
    name: "relay_register_email",
    description: "Register an email channel on the relay and send a verification link.",
    inputSchema: {
      type: "object",
      properties: {
        userEmail: { type: "string", description: "Email address to link." },
        agentId: { type: "string", description: "Optional connection label." },
        channelName: { type: "string", description: "Optional channel label." },
      },
      required: ["userEmail"],
    },
  },
  {
    name: "relay_check_messages",
    description: "Pull new inbound messages from the CHAOS relay, update the cursor, and wrap content in per-batch untrusted fences.",
    inputSchema: {
      type: "object",
      properties: {
        limit: { type: "integer", description: "Max messages to return (1-100, default 20)." },
        includeSeen: { type: "boolean", description: "Include already-seen messages from the relay window." },
      },
    },
  },
  {
    name: "relay_reply",
    description: "Send a reply back to a Telegram, Discord, or email thread (webhooks are inbound-only).",
    inputSchema: {
      type: "object",
      properties: {
        channelType: { type: "string", description: "Channel type (telegram, discord, email, webhook)." },
        channelId: { type: "string", description: "Channel ID from the inbound message." },
        content: { type: "string", description: "Reply text." },
        replyTo: { type: "string", description: "Optional inbound message ID being answered." },
      },
      required: ["channelType", "channelId", "content"],
    },
  },
  {
    name: "relay_device_link",
    description: "Mint a one-time browser URL to manage channels on this CHAOS relay identity.",
    inputSchema: { type: "object", properties: {} },
  },
];

async function handleToolCall(name, args = {}) {
  switch (name) {
    case "relay_setup": return setupSession(args);
    case "relay_status": return getStatus();
    case "relay_list_channels": return listChannels();
    case "relay_register_webhook": return registerWebhook(args);
    case "relay_register_telegram": return registerTelegram(args);
    case "relay_register_discord": return registerDiscord(args);
    case "relay_register_email": return registerEmail(args);
    case "relay_check_messages": return checkMessages(args);
    case "relay_reply": return sendReply(args);
    case "relay_device_link": return createDeviceLink();
    default:
      throw new Error(`Unknown tool: ${name}`);
  }
}

function send(msg) {
  process.stdout.write(`${JSON.stringify(msg)}\n`);
}

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });

rl.on("line", async (line) => {
  const trimmed = line.trim();
  if (!trimmed) return;
  let req;
  try {
    req = JSON.parse(trimmed);
  } catch {
    return;
  }
  const { id, method, params } = req;
  if (method === "notifications/initialized" || id === undefined) return;

  try {
    if (method === "initialize") {
      send({
        jsonrpc: "2.0",
        id,
        result: {
          protocolVersion: "2024-11-05",
          capabilities: { tools: {} },
          serverInfo: { name: "chaos-relay", version: "1.0.0" },
        },
      });
      return;
    }
    if (method === "ping") {
      send({ jsonrpc: "2.0", id, result: {} });
      return;
    }
    if (method === "tools/list") {
      send({ jsonrpc: "2.0", id, result: { tools: TOOLS } });
      return;
    }
    if (method === "tools/call") {
      const value = await handleToolCall(params?.name, params?.arguments);
      send({
        jsonrpc: "2.0",
        id,
        result: {
          content: [{ type: "text", text: JSON.stringify(value, null, 2) }],
        },
      });
      return;
    }
    send({
      jsonrpc: "2.0",
      id,
      error: { code: -32601, message: `Method not found: ${method}` },
    });
  } catch (err) {
    send({
      jsonrpc: "2.0",
      id,
      result: {
        content: [{ type: "text", text: err instanceof Error ? err.message : String(err) }],
        isError: true,
      },
    });
  }
});
