"""Turn the Music League exports in data/ into one stats page at docs/index.html.

    python3 build.py

League names aren't in the exports, so leagues.json maps each league id (the
zip's file name) to a display name and a turbo flag, which drives the page's
All / Turbo / Regular filter. New leagues get placeholder names; edit and rebuild. Song years, lengths and genres come from cache/ (see enrich.py);
anything missing there is just left out of those sections.
"""
import collections
import csv
import io
import json
import os
import re
import statistics
import zipfile
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
CACHE = os.path.join(ROOT, "cache")
OUT = os.path.join(ROOT, "docs", "index.html")
TEMPLATE = os.path.join(ROOT, "template.html")
LEAGUES_FILE = os.path.join(ROOT, "leagues.json")
SITE_FILE = os.path.join(ROOT, "site.json")
PLAYERS_FILE = os.path.join(ROOT, "players.json")  # optional {display name: player id} for renamed players
AVATARS_FILE = os.path.join(ROOT, "avatars.json")  # optional {player id: photo url} overrides
# Music League serves each player's profile photo (from Spotify) at a URL built from their id.
AVATAR_URL = "https://musicleague-user-assets.b-cdn.net/users/{id}/images/profile?aspect_ratio=1%3A1&height=144&optimizer=image&quality=75&width=144"

MIN_SONGS = 15  # minimum songs for per-song averages

# Broad genre buckets, matched in order against MusicBrainz artist tags.
GENRES = [
    ("Hip hop", ["hip hop", "hip-hop", "rap", "trap", "boom bap", "grime", "drill"]),
    ("Metal", ["metal", "metalcore", "grindcore", "deathcore", "djent"]),
    ("Punk", ["punk", "hardcore", "emo", "ska", "riot grrrl"]),
    ("Electronic / dance", ["electronic", "electronica", "house", "techno", "edm", "dance", "disco", "trance",
                            "drum and bass", "dubstep", "ambient", "idm", "trip hop",
                            "big beat", "electro"]),
    ("R&B / soul", ["soul", "r&b", "rnb", "rhythm and blues", "rhythm & blues", "funk", "motown", "neo soul",
                    "neo-soul", "quiet storm", "new jack swing", "gospel"]),
    ("Jazz / blues", ["jazz", "blues", "swing", "bebop", "big band", "bossa nova", "vocal jazz", "fusion"]),
    ("Country / Americana", ["country", "americana", "bluegrass", "alt-country", "outlaw country", "honky tonk"]),
    ("Latin / reggae", ["latin", "reggae", "reggaeton", "salsa", "dancehall", "cumbia", "bachata", "dub",
                        "afrobeat", "afrobeats", "bossa", "samba", "mpb", "tropical"]),
    ("Folk / singer-songwriter", ["folk", "singer-songwriter", "singer/songwriter", "acoustic", "indie folk",
                                 "folk rock"]),
    ("Indie / alternative", ["indie", "alternative", "alternative rock", "indie rock", "post-punk", "shoegaze",
                             "new wave", "grunge", "britpop", "dream pop", "lo-fi", "post-rock", "noise rock",
                             "art rock", "emo"]),
    ("Pop", ["pop", "teen pop", "dance-pop", "electropop", "k-pop", "adult contemporary"]),
    ("Rock", ["rock", "hard rock", "classic rock", "blues rock", "rock and roll", "rock & roll", "psychedelic rock",
              "progressive rock", "glam rock", "southern rock", "garage rock", "soft rock", "heartland rock"]),
    ("Classical / soundtrack", ["classical", "soundtrack", "score", "orchestral", "opera", "baroque", "musical",
                                "show tunes", "broadway", "film score", "video game music"]),
]


def tag_bucket(tag):
    """Map one MusicBrainz tag to a bucket: exact names first, then "...pop" compounds, then substrings."""
    t = tag.lower().strip()
    for bucket, keys in GENRES:
        if t in keys:
            return bucket
    if "indie" in t:
        return "Indie / alternative"
    if ("pop" in t.replace("-", " ").split() or t.endswith("pop")) and "punk" not in t:
        return "Pop"
    for bucket, keys in GENRES:
        if any(k in t for k in keys if len(k) > 3):
            return bucket
    return None


def genre_for(tags):
    """Pick the bucket whose matching tags carry the most votes."""
    if not tags:
        return None
    scores = collections.Counter()
    for tag, count in tags.items():
        bucket = tag_bucket(tag)
        if bucket:
            scores[bucket] += max(count, 0) + 1
    return scores.most_common(1)[0][0] if scores else None


def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def read_league(path):
    with zipfile.ZipFile(path) as z:
        def table(name):
            return list(csv.DictReader(io.StringIO(z.read(name + ".csv").decode("utf-8-sig"))))
        return {k: table(k) for k in ("competitors", "rounds", "submissions", "votes")}


def read_sections(path):
    """Newer Music League exports are one CSV holding [rounds], [submissions], [votes]... sections."""
    sections, name, rows = {}, None, []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.reader(f):
            if len(row) == 1 and re.fullmatch(r"\[\w+\]", row[0].strip()):
                if name:
                    sections[name] = rows
                name, rows = row[0].strip()[1:-1], []
            elif row and any(cell.strip() for cell in row):
                rows.append(row)
    if name:
        sections[name] = rows
    return {k: [dict(zip(v[0], r)) for r in v[1:]] for k, v in sections.items() if v}


def read_csv_export(path, lid, name_to_id):
    """Turn a one-file CSV export into the same tables the zip exports have.

    These exports name players by display name only, so names are matched to the
    player ids from the zip exports (plus players.json for anyone who renamed).
    """
    sec = read_sections(path)
    pid = lambda n: name_to_id.get(n.strip()) or "name:" + n.strip()
    rid = lambda pos: f"{lid}:{pos}"
    rounds = [{"ID": rid(r["position"]), "Created": r["opens_at"], "Name": r["title"],
               "Description": r.get("description", ""), "Playlist URL": ""} for r in sec.get("rounds", [])]
    closes = {rid(r["position"]): r.get("voting_closes_at") or r["opens_at"] for r in sec.get("rounds", [])}
    subs, track = [], {}
    for r in sec.get("submissions", []):
        uri = "spotify:track:" + r["spotify_track_id"]
        track[(r["round_position"], r["submitter_display_name"].strip())] = uri
        subs.append({"Spotify URI": uri, "Title": r["song_title"], "Album": "", "Artist(s)": r["song_artist"],
                     "Submitter ID": pid(r["submitter_display_name"]), "Created": r["submitted_at"],
                     "Comment": r.get("comment", ""), "Round ID": rid(r["round_position"]), "Visible To Voters": "Yes"})
    votes = []
    for r in sec.get("votes", []):
        uri = track.get((r["round_position"], r["submitter_display_name"].strip()))
        if uri:
            votes.append({"Spotify URI": uri, "Voter ID": pid(r["voter_display_name"]),
                          "Created": closes.get(rid(r["round_position"]), ""), "Points Assigned": r["points"],
                          "Comment": "", "Round ID": rid(r["round_position"])})
    names = {r["submitter_display_name"] for r in sec.get("submissions", [])}
    names |= {r["voter_display_name"] for r in sec.get("votes", [])}
    names |= {r["player_display_name"] for r in sec.get("standings", [])}
    return {"competitors": [{"ID": pid(n), "Name": n.strip()} for n in sorted(names)],
            "rounds": rounds, "submissions": subs, "votes": votes}


def load_exports():
    """Every league in data/: Music League zip exports, then one-file CSV exports (newest per league)."""
    raw = {}
    for fn in sorted(os.listdir(DATA)):
        if fn.endswith(".zip"):
            raw[fn[:-4]] = read_league(os.path.join(DATA, fn))
    name_to_id = {}
    for L in raw.values():
        for c in L["competitors"]:
            name_to_id[c["Name"].strip()] = c["ID"]
    name_to_id.update(load_json(PLAYERS_FILE, {}))
    newest = {}
    for fn in sorted(os.listdir(DATA)):
        m = re.fullmatch(r"(.+?)(?:-export-(\d{4}-\d{2}-\d{2}))?\.csv", fn)
        if m:
            newest[m.group(1)] = fn  # sorted, so a later export date wins
    for lid, fn in newest.items():
        raw[lid] = read_csv_export(os.path.join(DATA, fn), lid, name_to_id)
    return raw


def main():
    raw = load_exports()

    # Order leagues by when the first song was submitted
    def start(lid):
        return min((s["Created"] for s in raw[lid]["submissions"]), default="9999")

    order = sorted(raw, key=start)
    names_cfg = load_json(LEAGUES_FILE, {})
    changed = False
    for i, lid in enumerate(order):
        if lid not in names_cfg:
            first = datetime.fromisoformat(start(lid).replace("Z", "+00:00"))
            names_cfg[lid] = {"name": f"League {i + 1} · {first.strftime('%b %Y')}", "turbo": False}
            changed = True
    for lid, v in names_cfg.items():  # older files held just the name
        if isinstance(v, str):
            names_cfg[lid] = {"name": v, "turbo": False}
            changed = True
    if changed:
        with open(LEAGUES_FILE, "w", encoding="utf-8") as f:
            json.dump({k: names_cfg[k] for k in order}, f, indent=2, ensure_ascii=False)
    site_cfg = load_json(SITE_FILE, {"title": "Heavy Rotation", "group": "Our Music Leagues",
                                      "tagline": "Winners, flops, repeat offenders, and the people who vote the hardest."})
    if not os.path.exists(SITE_FILE):
        with open(SITE_FILE, "w", encoding="utf-8") as f:
            json.dump(site_cfg, f, indent=2)

    avatars = load_json(AVATARS_FILE, {})
    spotify = load_json(os.path.join(CACHE, "spotify.json"), {})
    mb_rec = load_json(os.path.join(CACHE, "mb_recordings.json"), {})
    mb_art = load_json(os.path.join(CACHE, "mb_artists.json"), {})

    # ---------- players ----------
    pname = {}
    for lid in order:  # later leagues win, so the newest name sticks
        for c in raw[lid]["competitors"]:
            pname[c["ID"]] = c["Name"].strip()

    # ---------- songs, rounds, scores ----------
    leagues, rounds, subs, votes = [], [], [], []
    for li, lid in enumerate(order):
        L = raw[lid]
        vs = L["votes"]
        pts = [int(v["Points Assigned"]) for v in vs]
        up_cap = max([p for p in pts if p > 0], default=0)
        down_cap = min([p for p in pts if p < 0], default=0)
        sub_by_round = collections.defaultdict(list)
        for s in L["submissions"]:
            sub_by_round[s["Round ID"]].append(s)
        round_rows = [r for r in L["rounds"] if sub_by_round.get(r["ID"])]
        round_rows.sort(key=lambda r: min(s["Created"] for s in sub_by_round[r["ID"]]))
        leagues.append({
            "id": lid, "i": li, "name": names_cfg[lid]["name"].strip(), "turbo": bool(names_cfg[lid].get("turbo")),
            "start": start(lid)[:10],
            "end": max((v["Created"] for v in vs), default=start(lid))[:10],
            "players": sorted({c["ID"] for c in L["competitors"]}),
            "up": up_cap, "down": down_cap,
            "rounds": [],
        })
        for ri, r in enumerate(round_rows):
            rid = r["ID"]
            rvotes = [v for v in vs if v["Round ID"] == rid]
            voters = {v["Voter ID"] for v in rvotes}
            rounds.append({"id": rid, "league": li, "n": ri + 1, "name": r["Name"].strip(),
                           "desc": r["Description"].strip(), "playlist": r["Playlist URL"],
                           "voters": len(voters)})
            leagues[-1]["rounds"].append(len(rounds) - 1)
            for s in sub_by_round[rid]:
                uri = s["Spotify URI"]
                sv = [v for v in rvotes if v["Spotify URI"] == uri]
                voted = s["Submitter ID"] in voters
                kept = [v for v in sv if voted or int(v["Points Assigned"]) < 0]
                tid = uri.split(":")[-1]
                sp = spotify.get(tid) or {}
                artists = sp.get("artists") or [a.strip() for a in s["Artist(s)"].split(",")]
                lead = artists[0] if artists else s["Artist(s)"]
                years = [y for y in (sp.get("year"), mb_rec.get(tid)) if y]
                subs.append({
                    "round": len(rounds) - 1, "league": li, "tid": tid,
                    "title": s["Title"].strip(), "artist": s["Artist(s)"].strip(), "lead": lead,
                    "by": s["Submitter ID"],
                    "score": sum(int(v["Points Assigned"]) for v in kept),
                    "lost": 0 if voted else sum(int(v["Points Assigned"]) for v in sv if int(v["Points Assigned"]) > 0),
                    "voted": voted,
                    "up": sum(int(v["Points Assigned"]) for v in kept if int(v["Points Assigned"]) > 0),
                    "upvoters": len({v["Voter ID"] for v in kept if int(v["Points Assigned"]) > 0}),
                    "downvoters": len({v["Voter ID"] for v in kept if int(v["Points Assigned"]) < 0}),
                    "year": min(years) if years else None,
                    "ms": sp.get("ms"),
                    "img": sp.get("image"),
                    "genre": genre_for(mb_art.get(lead)),
                })
            for v in rvotes:
                p = int(v["Points Assigned"])
                target = next((x for x in subs[-len(sub_by_round[rid]):] if x["tid"] == v["Spotify URI"].split(":")[-1]), None)
                votes.append({"round": len(rounds) - 1, "league": li, "voter": v["Voter ID"], "pts": p,
                              "to": target["by"] if target else None, "comment": bool(v["Comment"].strip())})

    # rank songs within each round (ties share the better rank)
    by_round = collections.defaultdict(list)
    for i, s in enumerate(subs):
        by_round[s["round"]].append(i)
    for rid, idxs in by_round.items():
        scores = sorted((subs[i]["score"] for i in idxs), reverse=True)
        for i in idxs:
            subs[i]["rank"] = scores.index(subs[i]["score"]) + 1
            subs[i]["last"] = subs[i]["score"] == scores[-1] and len(scores) > 1
            subs[i]["of"] = len(idxs)
            subs[i]["tied"] = scores.count(subs[i]["score"]) > 1
        rounds[rid]["avg"] = round(statistics.mean(scores), 1)

    # league standings
    for L in leagues:
        tot = collections.Counter()
        for s in subs:
            if s["league"] == L["i"]:
                tot[s["by"]] += s["score"]
        for p in L["players"]:
            tot.setdefault(p, 0)
        L["standings"] = [[p, t] for p, t in tot.most_common()]

    # players become small integers to keep the page light
    pids = sorted(pname, key=lambda p: pname[p].lower())
    px = {p: i for i, p in enumerate(pids)}
    for s in subs:
        s["by"] = px[s["by"]]
    for L in leagues:
        L["players"] = [px[p] for p in L["players"]]
        L["standings"] = [[px[p], t] for p, t in L["standings"]]

    data = {
        "site": site_cfg,
        "built": datetime.now().strftime("%B %-d, %Y"),
        "players": [pname[p] for p in pids],
        "avatars": [avatars.get(p) or (AVATAR_URL.format(id=p) if re.fullmatch(r"[0-9a-f]{32}", p) else None) for p in pids],
        "leagues": leagues,
        "rounds": rounds,
        "subs": subs,
        # [round, voter, points, submitter]
        "votes": [[v["round"], px[v["voter"]], v["pts"], px[v["to"]] if v["to"] else -1]
                  for v in votes if v["pts"] != 0],
        "genres": [g for g, _ in GENRES],
        "minSongs": MIN_SONGS,
    }
    with open(TEMPLATE, encoding="utf-8") as f:
        html = f.read()
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(html.replace("/*__DATA__*/null", blob))
    enriched = sum(1 for s in subs if s["year"])
    print(f"{len(leagues)} leagues, {len(rounds)} rounds, {len(subs)} songs, {len(votes)} votes, "
          f"{len(pname)} players; {enriched} songs with a year -> {OUT}")


if __name__ == "__main__":
    main()
