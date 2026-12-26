// GameCue's Kick sign-in relay (Cloudflare Worker). Kick only gives tokens to an app that proves itself with its
// Client Secret, and a secret inside a downloadable app isn't one, so it lives here. Nothing is stored or logged.
// Secrets to set: KICK_CLIENT_ID, KICK_CLIENT_SECRET
const KICK = "https://id.kick.com/oauth";
const REDIRECT = "http://localhost:47616/callback";   // Kick.REDIRECT in TwitchGameChanger.py

const reply = (status, body) => new Response(JSON.stringify(body), {
  status, headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } });

export default {
  async fetch(request, env) {
    const path = new URL(request.url).pathname;
    if (request.method !== "POST" || (path !== "/token" && path !== "/revoke")) return reply(404, { error: "not_found" });
    if (Number(request.headers.get("Content-Length") || Infinity) > 8192) return reply(413, { error: "too_big" });
    let form;
    try { form = await request.formData(); } catch { return reply(422, { error: "bad_form" }); }
    const pick = (...keys) => Object.fromEntries(keys.map((k) => [k, form.get(k)]));

    let fields, headers = {};
    if (path === "/revoke") {
      fields = pick("token");
      headers.Authorization = "Basic " + btoa(`${env.KICK_CLIENT_ID}:${env.KICK_CLIENT_SECRET}`);
    } else if (form.get("grant_type") === "authorization_code") {
      fields = { ...pick("grant_type", "code", "code_verifier"), redirect_uri: REDIRECT };
    } else if (form.get("grant_type") === "refresh_token") {
      fields = pick("grant_type", "refresh_token");
    } else return reply(422, { error: "unsupported_grant_type" });
    if (Object.values(fields).some((v) => typeof v !== "string" || !v)) return reply(422, { error: "missing_field" });
    if (path === "/token") Object.assign(fields, { client_id: env.KICK_CLIENT_ID, client_secret: env.KICK_CLIENT_SECRET });

    try {
      const r = await fetch(KICK + path, { method: "POST", headers, body: new URLSearchParams(fields) });
      const text = await r.text();
      let body = {};
      try { body = text ? JSON.parse(text) : {}; } catch { if (r.ok) return reply(502, { error: "bad_reply" }); }
      // The app signs people out on 400/401. A wrong secret here is our mistake, not theirs, so only
      // invalid_grant (their code or sign-in is no longer good) gets through as one.
      if ((r.status === 400 || r.status === 401) && body.error !== "invalid_grant") return reply(502, { error: "relay_keys" });
      return reply(r.status, body);
    } catch { return reply(502, { error: "kick_unreachable" }); }
  },
};
