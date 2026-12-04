"""
Dev-only tool: renders the SVG icons used by Twitch Game Changer 2.0 into small
PNGs and embeds them (base64) into ../icons.py so the app needs no image library
at runtime (Tk 8.6 reads PNG natively).

Icon sources (downloaded from the npm registry):
  * Lucide        https://lucide.dev          (ISC license)   -> UI icons
  * Simple Icons  https://simpleicons.org     (CC0 1.0)       -> platform logos

Usage:
  npm pack lucide-static simple-icons   (extract both into ICON_SRC)
  python build_icons.py <ICON_SRC>
Requires Node + Playwright (Chromium) to rasterise the SVGs.
"""
import base64
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "icons.py")
SCALES = (1.0, 1.5, 2.0)

COLORS = {
    "text": "#f4f4f5",
    "muted": "#a1a1aa",
    "dim": "#71717a",
    "accent": "#a970ff",
    "green": "#34d399",
    "red": "#f87171",
    "amber": "#fbbf24",
    "dark": "#0b0b0c",
}

# (key, set, source name, color, logical px)
SPEC = [
    ("logo", "lucide", "gamepad-2", "text", 22),
    ("library", "lucide", "library", "muted", 18),
    ("library_on", "lucide", "library", "text", 18),
    ("hidden", "lucide", "eye-off", "muted", 18),
    ("hidden_on", "lucide", "eye-off", "text", 18),
    ("twitch_nav", "si", "twitch", "muted", 17),
    ("twitch_nav_on", "si", "twitch", "text", 17),
    ("search", "lucide", "search", "dim", 16),
    ("scan", "lucide", "refresh-cw", "dark", 16),
    ("plus", "lucide", "plus", "text", 16),
    ("hide_row", "lucide", "eye-off", "dim", 16),
    ("hide_row_hover", "lucide", "eye-off", "red", 16),
    ("restore", "lucide", "rotate-ccw", "text", 15),
    ("folder", "lucide", "folder-open", "text", 15),
    ("download", "lucide", "download", "dark", 16),
    ("ok", "lucide", "circle-check", "green", 18),
    ("warn", "lucide", "circle-alert", "amber", 18),
    ("error", "lucide", "circle-alert", "red", 18),
    ("info", "lucide", "info", "accent", 18),
    ("power", "lucide", "power", "text", 15),
    ("logout", "lucide", "log-out", "muted", 15),
    ("game", "lucide", "gamepad-2", "text", 20),
    ("game_dim", "lucide", "gamepad-2", "dim", 20),
    ("empty", "lucide", "gamepad-2", "dim", 44),
    ("chat", "lucide", "message-circle", "muted", 20),
    ("arrow", "lucide", "arrow-right", "dim", 14),
    ("update", "lucide", "sparkles", "green", 15),
    ("user", "lucide", "user", "muted", 16),
    ("close", "lucide", "x", "muted", 16),
    ("twitch", "si", "twitch", "accent", 22),
    ("twitch_btn", "si", "twitch", "text", 16),
    ("shield", "lucide", "shield-check", "green", 16),
    ("lock", "lucide", "lock", "muted", 14),
    ("key", "lucide", "key-round", "muted", 14),
    ("check_sm", "lucide", "check", "green", 14),
    ("check_dark", "lucide", "check", "dark", 14),
    ("copy", "lucide", "copy", "text", 15),
    ("external", "lucide", "external-link", "text", 15),
    ("clock", "lucide", "clock", "dim", 14),
    ("view_list", "lucide", "list", "dim", 16),
    ("view_list_on", "lucide", "list", "text", 16),
    ("view_grid", "lucide", "layout-grid", "dim", 16),
    ("view_grid_on", "lucide", "layout-grid", "text", 16),
    # platform logos (white, drawn on a coloured chip)
    ("p_steam", "si", "steam", "text", 12),
    ("p_epic", "si", "epicgames", "text", 12),
    ("p_gog", "si", "gogdotcom", "text", 12),
    ("p_battlenet", "si", "battledotnet", "text", 12),
    ("p_riot", "si", "riotgames", "text", 12),
    ("p_ea", "si", "ea", "text", 12),
    ("p_ubisoft", "si", "ubisoft", "text", 12),
    ("p_xbox", "lucide", "gamepad", "text", 12),
    ("p_other", "lucide", "folder", "text", 12),
]

RENDER_JS = r"""
const { chromium } = require('playwright');
const fs = require('fs');
(async () => {
  const jobs = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
  const browser = await chromium.launch();
  const page = await browser.newPage({ deviceScaleFactor: 1 });
  const out = {};
  for (const j of jobs) {
    const html = `<html><body style="margin:0;background:transparent">
      <div id="i" style="width:${j.px}px;height:${j.px}px;color:${j.color};display:flex">
      ${j.svg}</div></body></html>`;
    await page.setContent(html);
    const buf = await page.locator('#i').screenshot({ omitBackground: true });
    out[j.id] = buf.toString('base64');
  }
  fs.writeFileSync(process.argv[3], JSON.stringify(out));
  await browser.close();
})();
"""


def load_svg(src_root, icon_set, name, color):
    if icon_set == "lucide":
        path = os.path.join(src_root, "lucide", "package", "icons", name + ".svg")
    else:
        path = os.path.join(src_root, "si", "package", "icons", name + ".svg")
    with open(path, encoding="utf-8") as f:
        svg = f.read()
    svg = svg[svg.index("<svg"):]
    # make the SVG fill its box
    svg = svg.replace('width="24"', 'width="100%"').replace('height="24"', 'height="100%"')
    if icon_set == "si":
        svg = svg.replace("<svg ", '<svg width="100%" height="100%" fill="currentColor" ', 1)
    return svg


def main():
    src_root = sys.argv[1]
    jobs = []
    for key, icon_set, name, color, size in SPEC:
        svg = load_svg(src_root, icon_set, name, COLORS[color])
        for s in SCALES:
            jobs.append({"id": f"{key}|{s}", "svg": svg, "px": round(size * s), "color": COLORS[color]})
    with tempfile.TemporaryDirectory() as tmp:
        jobs_file = os.path.join(tmp, "jobs.json")
        out_file = os.path.join(tmp, "out.json")
        js_file = os.path.join(tmp, "render.js")
        with open(jobs_file, "w") as f:
            json.dump(jobs, f)
        with open(js_file, "w") as f:
            f.write(RENDER_JS)
        env = dict(os.environ, NODE_PATH=subprocess.check_output(["npm", "root", "-g"], text=True).strip())
        subprocess.check_call(["node", js_file, jobs_file, out_file], env=env)
        with open(out_file) as f:
            rendered = json.load(f)

    icons = {}
    for k, b64 in rendered.items():
        key, s = k.split("|")
        icons.setdefault(key, {})[s] = b64
    with open(OUT, "w", encoding="utf-8") as f:
        f.write('"""Auto-generated by tools/build_icons.py - do not edit.\n\n'
                'Icons: Lucide (ISC License, https://lucide.dev) and\n'
                'Simple Icons (CC0 1.0, https://simpleicons.org). Rendered to PNG.\n"""\n')
        f.write("ICONS = {\n")
        for key in sorted(icons):
            f.write(f"    {key!r}: {{\n")
            for s in sorted(icons[key]):
                f.write(f"        {s!r}: {icons[key][s]!r},\n")
            f.write("    },\n")
        f.write("}\n")
    total = sum(len(base64.b64decode(v)) for d in icons.values() for v in d.values())
    print(f"wrote {OUT}: {len(icons)} icons, {total/1024:.1f} KB of PNG data")


if __name__ == "__main__":
    main()
