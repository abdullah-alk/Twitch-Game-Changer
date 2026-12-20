"""Smarter category names, Minecraft as one game, and Steam covers behind hashed paths."""
import os, sys, tempfile, time
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_channel as T          # its fake Twitch API (its own checks run first)
M = T.M
cm = M.category_matches

# Roman numerals, accents and "&"
assert cm("Slay the Spire 2", "Slay the Spire II") and cm("Final Fantasy VII", "Final Fantasy 7")
assert cm("Pokémon Legends: Z-A", "Pokemon Legends: Z-A") and cm("Ratchet & Clank", "Ratchet and Clank")
assert not cm("Slay the Spire", "Slay the Spire II")          # a sequel is still a different game
assert not cm("Mega Man X", "Mega Man 10")                     # single letters stay letters
assert cm("ELDEN RING Deluxe Edition", "Elden Ring")
assert M.numeral_variant("Slay the Spire 2") == "Slay the Spire II"
assert M.numeral_variant("Hades II") == "Hades 2" and M.numeral_variant("Hades") is None

# Twitch lookup: numeral spelling and the name before a subtitle
T.CATS.update({"Slay the Spire II": "sts2", "Vampire Crawlers": "vc", "Halo": "halo"})
t = T.t
assert t._lookup("Slay the Spire 2")[:2] == ("sts2", "Slay the Spire II")
assert t._lookup("Vampire Crawlers: The Turbo Wildcard from Vampire Survivors")[:2] == ("vc", "Vampire Crawlers")
assert t._lookup("Halo: Spartan Assault")[3] is True           # one word before the subtitle: not guessed
# "Games + Demos" answers from older matching are asked again
t.categories["slaythespire2"] = {"id": M.GAMES_DEMOS[0], "name": M.GAMES_DEMOS[1], "art": "", "at": time.time(),
                                 "fallback": True}
assert t.find_category("Slay the Spire 2") == ("sts2", "Slay the Spire II")

# Minecraft: Java, Bedrock and the launcher are one entry; the launcher's folder never counts
raw = [("Minecraft Launcher", "Xbox", r"C:\XboxGames\Minecraft Launcher\Content", None),
       ("Minecraft for Windows", "Xbox", r"C:\XboxGames\Minecraft for Windows\Content", None),
       ("Minecraft: Java Edition", "Other", None, None)]
gs = M.merge_games(raw, set())
assert [g.name for g in gs] == ["Minecraft"], [g.name for g in gs]
assert gs[0].dirs == [r"C:\XboxGames\Minecraft for Windows\Content"], gs[0].dirs
only = M.merge_games(raw[:1], set())                          # just the launcher: still listed, no folders
assert [(g.name, g.dirs) for g in only] == [("Minecraft", [])]
M.write_json(M.GAMES_FILE, {"version": 1, "games": [
    {"name": "Minecraft Launcher", "platforms": ["Xbox"], "dirs": [r"C:\XboxGames\Minecraft Launcher\Content"], "exes": []}]})
assert [(g.name, g.dirs) for g in M.load_games()] == [("Minecraft", [])]   # an old library is fixed on load

# Steam covers: the hashed path from the store API, and nothing for a mismatched answer
h = "d2b2ab54dfdf9304856d25867bb6d659562d6d10"
def fake(method, url, params=None, **kw):
    assert "IStoreBrowseService" in url
    return 200, {"response": {"store_items": [{"assets": {"asset_url_format": f"steam/apps/3265700/${{FILENAME}}?t=1",
                 "library_capsule_2x": f"{h}/library_capsule_2x.jpg", "library_capsule": f"{h}/library_capsule.jpg"}}]}}
real, M.http = M.http, fake
urls = [u for _, u in M.steam_asset_covers("3265700")]
assert urls[0] == f"https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/3265700/{h}/library_capsule_2x.jpg?t=1", urls
assert M.steam_asset_covers("570") == []                      # answer for another app: ignored
M.http = real
assert M.steam_cdn_covers("1")[0] == ("steam_assets", "1")
print("PASS test_names")
