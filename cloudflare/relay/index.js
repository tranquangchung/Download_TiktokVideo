// The app opens a WebSocket to this Durable Object, and visitor requests travel back through it.
import { DurableObject } from "cloudflare:workers";

const MAX_BODY = 64 * 1024;
const OFFLINE = "The download server is offline. Please try again later.";
const text = (body, status) => new Response(body, { status, headers: { "Content-Type": "text/plain; charset=utf-8" } });

async function sameSecret(a, b) {
  const enc = new TextEncoder();
  const [x, y] = await Promise.all([a, b].map(v => crypto.subtle.digest("SHA-256", enc.encode(v))));
  return crypto.subtle.timingSafeEqual(x, y);
}

export class Relay extends DurableObject {
  pending = new Map(); // id -> { ws, resolve, writer, queue }
  nextId = Math.floor(Math.random() * 1e9);

  async fetch(request) {
    const url = new URL(request.url);
    if (url.pathname === "/__agent") return this.connectAgent(request);

    const ws = this.ctx.getWebSockets().findLast(w => w.readyState === WebSocket.OPEN);
    if (!ws) return text(OFFLINE, 503);
    const body = request.body ? await request.text() : "";
    if (body.length > MAX_BODY) return text("Request too large.", 413);

    const id = (this.nextId = (this.nextId + 1) % 0xffffffff);
    const headers = {};
    for (const name of ["content-type", "range", "if-range", "cf-connecting-ip"]) {
      const value = request.headers.get(name);
      if (value) headers[name] = value;
    }
    const answer = new Promise(resolve => this.pending.set(id, { ws, resolve, queue: Promise.resolve() }));
    ws.send(JSON.stringify({ id, method: request.method, path: url.pathname + url.search, headers, body }));
    const timer = setTimeout(() => this.fail(id), 30000);
    const response = await answer;
    clearTimeout(timer);
    return response;
  }

  async connectAgent(request) {
    if (!this.env.RELAY_KEY || !(await sameSecret(request.headers.get("x-relay-key") || "", this.env.RELAY_KEY)))
      return text("Invalid key.", 403);
    if (request.headers.get("upgrade") !== "websocket") return text("WebSocket required.", 426);
    for (const old of this.ctx.getWebSockets()) { this.dropAll(old); old.close(1012, "replaced"); }
    const [client, server] = Object.values(new WebSocketPair());
    this.ctx.acceptWebSocket(server);
    return new Response(null, { status: 101, webSocket: client });
  }

  webSocketMessage(ws, message) {
    if (typeof message !== "string") {
      const id = new DataView(message).getUint32(0);
      const job = this.pending.get(id);
      if (!job?.writer) return;
      // Acknowledge only after the browser has taken the chunk, so the app cannot flood memory.
      job.queue = job.queue.then(() => job.writer.write(new Uint8Array(message, 4)))
        .then(() => ws.send(JSON.stringify({ id, ack: true })))
        .catch(() => this.cancel(id));
      return;
    }
    const msg = JSON.parse(message);
    const job = this.pending.get(msg.id);
    if (!job) return;
    if (msg.end) {
      this.pending.delete(msg.id);
      job.queue.then(() => job.writer?.close()).catch(() => {});
    } else if (msg.error) {
      this.fail(msg.id);
    } else {
      const length = msg.headers["content-length"];
      const empty = msg.nobody;
      const { readable, writable } = empty ? {} : length ? new FixedLengthStream(Number(length)) : new TransformStream();
      job.writer = writable?.getWriter();
      job.writer?.closed.catch(() => {});
      job.resolve(new Response(empty ? null : readable, { status: msg.status, headers: msg.headers }));
    }
  }

  cancel(id) {
    const job = this.pending.get(id);
    this.pending.delete(id);
    try { job?.ws.send(JSON.stringify({ id, cancel: true })); } catch {}
  }

  fail(id) {
    const job = this.pending.get(id);
    this.cancel(id);
    job?.writer?.abort("offline").catch(() => {});
    job?.resolve(text(OFFLINE, 503));
  }

  dropAll(ws) { for (const [id, job] of this.pending) if (job.ws === ws) this.fail(id); }
  webSocketClose(ws) { this.dropAll(ws); }
  webSocketError(ws) { this.dropAll(ws); }
}

export default { fetch: () => text("Not found", 404) };
