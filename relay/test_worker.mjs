// node relay/test_worker.mjs   (a fake Kick, no network)
import assert from "node:assert";
import worker from "./worker.mjs";
const env = { KICK_CLIENT_ID: "cid", KICK_CLIENT_SECRET: "s3cret" };
let sent, answer = [200, '{"access_token":"a"}'];
globalThis.fetch = async (url, o) => { sent = { url, h: o.headers, f: Object.fromEntries(o.body) }; if (!answer) throw Error("down"); return new Response(answer[1] || null, { status: answer[0] }); };
const post = async (path, f, method = "POST") => {
  const body = new URLSearchParams(f).toString(); sent = null;
  const r = await worker.fetch(new Request("https://r.example" + path, method === "GET" ? {} : { method, body,
    headers: { "Content-Type": "application/x-www-form-urlencoded", "Content-Length": String(body.length) } }), env);
  return [r.status, await r.json()];
};
const code = { grant_type: "authorization_code", code: "c", code_verifier: "v", redirect_uri: "https://evil.example", client_id: "x" };
assert.deepEqual(await post("/token", code), [200, { access_token: "a" }]);
assert.deepEqual(sent.f, { grant_type: "authorization_code", code: "c", code_verifier: "v", redirect_uri: "http://localhost:47616/callback", client_id: "cid", client_secret: "s3cret" });
await post("/token", { grant_type: "refresh_token", refresh_token: "r" });
assert.equal(sent.f.refresh_token, "r");
// only sign-in and renewal: nobody gets app tokens or anything else through here
for (const f of [{ grant_type: "client_credentials" }, {}, { grant_type: "refresh_token" }]) { assert.equal((await post("/token", f))[0], 422); assert.equal(sent, null); }
assert.equal((await post("/token", {}, "GET"))[0], 404); assert.equal((await post("/other", code))[0], 404);
assert.equal((await post("/token", { ...code, code: "x".repeat(9000) }))[0], 413);
answer = [401, '{"error":"invalid_grant"}']; assert.equal((await post("/token", code))[0], 401);        // theirs: sign in again
answer = [401, '{"error":"invalid_client"}']; assert.deepEqual(await post("/token", code), [502, { error: "relay_keys" }]);   // ours
answer = [401, "Unauthorized"]; assert.equal((await post("/token", code))[0], 502);
answer = [403, "<html>"]; assert.equal((await post("/token", code))[0], 403);
answer = null; assert.equal((await post("/token", code))[0], 502);
answer = [200, ""]; assert.deepEqual(await post("/revoke", { token: "t" }), [200, {}]);
assert.equal(sent.h.Authorization, "Basic " + btoa("cid:s3cret")); assert.deepEqual(sent.f, { token: "t" });
console.log("RELAY TESTS PASSED");
