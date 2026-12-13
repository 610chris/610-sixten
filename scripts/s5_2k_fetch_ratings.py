#!/usr/bin/env python3
"""NBA 2K27 現役選手レーティング取得（標準ライブラリのみ）。
取得元: https://www.nba2kapi.com/teams/<slug> （HTMLページ。robots.txt は /api/ と /dashboard のみ禁止＝ページは許可）
        データ元は 2kratings.com を週次でスクレイプしたもの（サイト自身の説明）。
使い方: python3 scripts/s5_2k_fetch_ratings.py [出力JSON(省略時は site/assets/s5/2k/ratings.json)]
失敗(30チーム未満/選手数が極端に少ない)なら exit 1 で JSON を書かない＝古い JSON を守る。
選手・OVR・チーム等が前回と同じなら書き換えない(updated も動かさない)＝変化がある時だけ commit される。
STARTING 5IVE「2Kドラフト」(site/media/starting5ive/2k-draft/)用。GitHub Actions s5-2k-ratings.yml が1日1回実行。
2026-12-13 作成(案件 S5_2Kドラフト 工程2の試作を移設)。
"""
import html, json, re, sys, time, urllib.parse, urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE = "https://www.nba2kapi.com/teams/"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
SLEEP = 2.5  # 秒。30ページを約75秒かけて取る
TEAMS = [  # (slug, 略称)
 ("atlanta-hawks","ATL"),("boston-celtics","BOS"),("brooklyn-nets","BKN"),("charlotte-hornets","CHA"),
 ("chicago-bulls","CHI"),("cleveland-cavaliers","CLE"),("dallas-mavericks","DAL"),("denver-nuggets","DEN"),
 ("detroit-pistons","DET"),("golden-state-warriors","GSW"),("houston-rockets","HOU"),("indiana-pacers","IND"),
 ("los-angeles-clippers","LAC"),("los-angeles-lakers","LAL"),("memphis-grizzlies","MEM"),("miami-heat","MIA"),
 ("milwaukee-bucks","MIL"),("minnesota-timberwolves","MIN"),("new-orleans-pelicans","NOP"),("new-york-knicks","NYK"),
 ("oklahoma-city-thunder","OKC"),("orlando-magic","ORL"),("philadelphia-76ers","PHI"),("phoenix-suns","PHX"),
 ("portland-trail-blazers","POR"),("sacramento-kings","SAC"),("san-antonio-spurs","SAS"),("toronto-raptors","TOR"),
 ("utah-jazz","UTA"),("washington-wizards","WAS"),
]
POSCODE = {"POINT GUARD":"PG","SHOOTING GUARD":"SG","SMALL FORWARD":"SF","POWER FORWARD":"PF","CENTER":"C"}

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")

def parse_team(page):
    # 選手写真: <img alt="名前" ... src="/_next/image?url=<2kratings画像URL>&...">
    imgs = {}
    for m in re.finditer(r'<img alt="([^"]+)"[^>]*? src="/_next/image\?url=([^&"]+)', page):
        u = urllib.parse.unquote(m.group(2))
        if "2K-Photo" in u or "/wp-content/uploads/" in u and "Logo" not in u:
            imgs.setdefault(html.unescape(m.group(1)), u)
    body = re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.S)
    toks = [html.unescape(t).strip() for t in re.split(r"<[^>]+>", body)]
    toks = [t for t in toks if t]
    players = []
    i = 0
    n = len(toks)
    bench = False
    while i < n:
        t = toks[i]
        if t == "THE BENCH":
            bench = True; i += 1; continue
        m = re.match(r"^(PG|SG|SF|PF|C) — ([A-Z ]+)$", t)
        if m and not bench:  # 先発: 「PG — POINT GUARD」「★(任意)」「OVR」「名前」
            j = i + 1
            if j < n and toks[j] == "★": j += 1
            if j + 1 < n and toks[j].isdigit():
                players.append({"name": toks[j+1], "pos": m.group(1), "ovr": int(toks[j])})
                i = j + 2; continue
        if bench and i + 2 < n and re.match(r"^(?:6TH MAN · )?((?:PG|SG|SF|PF|C)(?:/(?:PG|SG|SF|PF|C))*)$", toks[i+1]) and toks[i+2].isdigit():
            pm = re.match(r"^(?:6TH MAN · )?(.+)$", toks[i+1])
            players.append({"name": t, "pos": pm.group(1), "ovr": int(toks[i+2])})
            i += 3; continue
        if bench and t in ("SOLID TOP END","REAL SHOOTING","PAINT PROTECTED") or (bench and t.startswith("nba2kapi")):
            break
        i += 1
    for p in players:
        if p["name"] in imgs: p["img"] = imgs[p["name"]]
    return players

def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "site/assets/s5/2k/ratings.json"
    allp, ok = [], 0
    for k, (slug, abbr) in enumerate(TEAMS):
        if k: time.sleep(SLEEP)
        try:
            page = get(BASE + slug)
        except Exception as e:
            print(f"[NG] {slug}: {e}", file=sys.stderr); continue
        tname = re.search(r"<title>(.*?) NBA 2K27", page)
        team = html.unescape(tname.group(1)) if tname else slug.replace("-", " ").title()
        ps = parse_team(page)
        if len(ps) < 10:
            print(f"[NG] {slug}: 選手{len(ps)}人しか取れず", file=sys.stderr); continue
        ok += 1
        for p in ps:
            p.update({"team": team, "team_abbr": abbr})
            allp.append(p)
        print(f"[ok] {abbr} {len(ps)}人", file=sys.stderr)
    if ok < 30 or len(allp) < 350:
        print(f"失敗: チーム{ok}/30 選手{len(allp)}。JSONは書かない", file=sys.stderr); sys.exit(1)
    allp.sort(key=lambda p: (-p["ovr"], p["name"]))
    try:
        prev = json.loads(out.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        prev = {}
    if prev.get("players") == allp:
        print(f"変化なし: {out} は書き換えない(チーム{ok} 選手{len(allp)})", file=sys.stderr); return
    data = {"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": "https://www.nba2kapi.com/teams (data from 2kratings.com)",
            "players": allp}
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"書き出し: {out} チーム{ok} 選手{len(allp)}", file=sys.stderr)

if __name__ == "__main__":
    main()
