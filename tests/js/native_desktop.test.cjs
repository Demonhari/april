"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");

const auth = require(path.join(__dirname, "../../apps/desktop/web/token_bridge.js"));
const core = require(path.join(__dirname, "../../apps/desktop/web/core_client.js"));

async function main() {
  const received = [];
  const bridge = {
    async request(method, url, body, type) {
      received.push({ method, url, body, type });
      if (url === "/capabilities") {
        return { ok: true, status: 200, data: {
          features: { events: false }, capabilities: []
        }, error: null };
      }
      return { ok: true, status: 200, data: { answer: 42 }, error: null };
    },
    async stream_start(route, body) {
      assert.equal(route, "/chat/stream");
      assert.equal(body.message, "hello");
      return { ok: true, id: "00112233" };
    },
    async stream_next(_id) {
      return { done: true, events: [
        { request_id: "local", event: "token", payload: { text: "Hi" } },
        { request_id: "local", event: "done", payload: {} },
      ] };
    },
    async stream_cancel(_id) {},
  };
  const fakeWindow = {
    location: { hash: "", pathname: "/desktop", search: "" },
    history: { replaceState() {} },
    addEventListener() {},
    pywebview: { api: bridge },
  };
  const login = await auth.acquireToken(fakeWindow);
  assert.deepEqual(login, { token: "native", source: "native" });
  globalThis.pywebview = { api: bridge };
  const client = core.createCoreClient({
    token: login.token, onOnline() {},
    fetch() { throw new Error("Native client must not perform HTTP fetch"); },
  });
  const result = await client.get("/probe");
  assert.equal(result.data.answer, 42);
  const events = [];
  const response = await client.stream(
    "/chat/stream", { message: "hello" }, event => events.push(event.event), null
  );
  assert.equal(response.ok, true);
  assert.deepEqual(events, ["token", "done"]);
  assert.deepEqual(received.map(x => x.url), ["/probe"]);
  assert(!received.some(x => JSON.stringify(x).includes("Bearer")));
  delete globalThis.pywebview;
  console.log("APRIL native WebView transport: PASS");
}

main().catch(err => { console.error(err); process.exitCode = 1; });
