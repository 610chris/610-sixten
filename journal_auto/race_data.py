"""推移リール（得点ランキングのバーチャートレース）のデータを作る。

ESPN 公開API（site.api.espn.com・score_scan.py と同じホスト）から NBA レギュラーシーズンの
選手別1試合ログを集め、全選手×全日の「その日までの1試合平均得点」と規定到達フラグを出す。

出力（journal_video/src/ に上書き・RaceVideo.tsx が静的 import する）:
  race-data-v2.json  {dates, players:{pid:{en,ja,team,v,q}}}
  race-meta.json     {season, opening, display_start, data_through, names_missing, ...}

状態（state_dir・Actions では Release race-reels の添付・手元では --state-dir）:
  race_gamelog.json  取得済みの試合ログ（毎回は直近だけ取り直す）
  race_names_ja.json Wikidata で引けた名前（次回読む）

仕様の出どころ: 案件 20261206_610リール参考分析 out/24_仕組み設計.md §5（デモの fetch_espn.py /
build_race_all.py / export_race_all.py と同じ計算）。
"""
import collections, concurrent.futures as cf, datetime, json, math, os, re, sys, time
import unicodedata, urllib.parse, urllib.request
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "journal_video", "src")
API = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
UA = {"User-Agent": "Mozilla/5.0"}
ET = ZoneInfo("America/New_York")
REFETCH_DAYS = 3          # ESPN は後から記録訂正が入るので、保存済み最終日のこの日数前から取り直す
QUAL_RATE = 0.7           # 規定: チーム試合数の70%以上
QUAL_MIN_GP = 3           # 規定: 3試合以上
START_TEAM_GAMES = 3      # 表示開始日 = 全チームがこの試合数をこなした最初の日
KEEP_TOP = 20             # 書き出す選手 = いずれかの日に規定内でこの順位以内に入った選手（表は10位まで）
NAME_TOP = 15             # カタカナ名を用意する範囲（いずれかの日の規定内 上位15）
SKIP_STATUS = {"STATUS_POSTPONED", "STATUS_CANCELED", "STATUS_SUSPENDED", "STATUS_FORFEIT"}


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def norm_name(s):
    s = unicodedata.normalize("NFKD", s or "")
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in s if not unicodedata.combining(c)).lower())


def get(url, tries=3):
    err = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return json.load(r)
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f"取得失敗（{tries}回）{url}: {err}")


def season_of(today_et):
    """ET の日付 → (表記 '2026-27', 走査開始日)。8月以降は新シーズン扱い"""
    y = today_et.year if today_et.month >= 8 else today_et.year - 1
    return f"{y}-{(y + 1) % 100:02d}", datetime.date(y, 10, 1)


def scoreboard_day(d):
    """その日のレギュラーシーズンの試合 → (完了した日か, [(event_id, name)])"""
    sb = get(f"{API}/scoreboard?dates={d:%Y%m%d}")
    games, complete = [], True
    for e in sb.get("events", []):
        if (e.get("season") or {}).get("type") != 2:
            continue
        st = e["status"]["type"]
        if st.get("name") in SKIP_STATUS:
            continue
        if st.get("name") != "STATUS_FINAL":
            complete = False
            continue
        games.append([e["id"], e.get("name", "")])
    return complete, games


def box(game_id, date):
    s = get(f"{API}/summary?event={game_id}")
    rows = []
    for t in (s.get("boxscore") or {}).get("players", []):
        abbr = t["team"]["abbreviation"]
        for st in t["statistics"]:
            labels = st["labels"]
            ip = labels.index("PTS")
            for a in st["athletes"]:
                if a.get("didNotPlay") or not a.get("stats"):
                    continue
                rows.append({"date": date, "game": game_id, "team": abbr, "pid": a["athlete"]["id"],
                             "name": a["athlete"]["displayName"], "pts": int(a["stats"][ip])})
    return rows


def update_gamelog(state_dir, today_et=None):
    """race_gamelog.json を直近だけ取り直して更新 → (gamelog, data_through(str|None), 新しい日があったか)"""
    today_et = today_et or datetime.datetime.now(ET).date()
    season, scan_from = season_of(today_et)
    path = os.path.join(state_dir, "race_gamelog.json")
    gl = json.load(open(path)) if os.path.exists(path) else {}
    if gl.get("season") != season:
        gl = {"season": season, "days": {}, "rows": {}}
    prev_through = gl.get("data_through")
    prev_games = sum(len(v["games"]) for v in gl["days"].values())
    done = sorted(d for d, v in gl["days"].items() if v.get("complete"))
    if done:
        refetch_from = datetime.date.fromisoformat(done[-1]) - datetime.timedelta(days=REFETCH_DAYS)
    else:
        refetch_from = scan_from
    d = max(scan_from, refetch_from)
    t0 = time.time()
    n_sb = 0
    through = None
    # 完了した日（全試合 FINAL）だけを採る。最初の未完了日で止める（当日の部分日は混ぜない）
    for k in [x for x in sorted(gl["days"]) if x >= d.isoformat()]:
        gl["days"].pop(k)
    while d <= today_et:
        complete, games = scoreboard_day(d)
        n_sb += 1
        if not complete:
            break
        gl["days"][d.isoformat()] = {"complete": True, "games": games}
        d += datetime.timedelta(days=1)
    days = sorted(gl["days"])
    through = next((x for x in reversed(days) if gl["days"][x]["games"]), None)
    # 試合ログ: 取り直し範囲の試合と、まだ持っていない試合だけ summary を引く
    need = [(gid, day) for day in days for gid, _ in gl["days"][day]["games"]
            if day >= max(scan_from, refetch_from).isoformat() or gid not in gl["rows"]]
    with cf.ThreadPoolExecutor(8) as ex:
        for (gid, day), rows in zip(need, ex.map(lambda t: box(*t), need)):
            gl["rows"][gid] = rows
    n_games = sum(len(v["games"]) for v in gl["days"].values())
    if n_games < prev_games:
        raise SystemExit(f"検算NG: 試合数が減った {prev_games} → {n_games}")
    gl["data_through"] = through
    gl["fetched_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    json.dump(gl, open(path, "w"), ensure_ascii=False, separators=(",", ":"))
    log(f"ESPN: scoreboard {n_sb}回・summary {len(need)}回・{time.time() - t0:.1f}秒・"
        f"試合 {n_games}・最終日 {through}（前回 {prev_through}）")
    return gl, through, through != prev_through


def aggregate(gl):
    """デモの build_race_all.py + export_race_all.py と同じ計算"""
    rows = [r for gid, rs in gl["rows"].items() for r in rs]
    dates = sorted({r["date"] for r in rows})
    by_date = collections.defaultdict(list)
    for r in rows:
        by_date[r["date"]].append(r)
    team_games, seen, pl = collections.Counter(), set(), {}
    V, Q, GP, TG = {}, {}, {}, []
    for di, dt in enumerate(dates):
        for r in by_date[dt]:
            k = (r["team"], r["game"])
            if k not in seen:
                seen.add(k)
                team_games[r["team"]] += 1
            p = pl.setdefault(r["pid"], {"en": r["name"], "team": r["team"], "gp": 0, "pts": 0})
            p["gp"] += 1
            p["pts"] += r["pts"]
            p["team"] = r["team"]
            if r["pid"] not in V:
                V[r["pid"]] = [None] * len(dates)
                Q[r["pid"]] = [0] * len(dates)
                GP[r["pid"]] = [0] * len(dates)
        for pid, p in pl.items():
            V[pid][di] = round(p["pts"] / p["gp"], 3)
            Q[pid][di] = 1 if p["gp"] >= max(1, math.ceil(team_games[p["team"]] * QUAL_RATE)) else 0
            GP[pid][di] = p["gp"]
        TG.append(dict(team_games))
    teams = {r["team"] for r in rows}
    S = next((i for i, tg in enumerate(TG) if len(tg) >= 30 and min(tg.get(t, 0) for t in teams) >= START_TEAM_GAMES), None)
    if S is None:
        raise SystemExit("まだ全チームが3試合をこなしていない（表示開始日が無い）")
    out_dates = dates[S:]
    players = {}
    for pid, p in pl.items():
        v = V[pid][S:]
        q = [qq if g >= QUAL_MIN_GP else 0 for qq, g in zip(Q[pid][S:], GP[pid][S:])]
        if all(x is None for x in v):
            continue
        first = next(x for x in v if x is not None)
        filled, last = [], first
        for x in v:
            last = x if x is not None else last
            filled.append(round(last, 2))
        players[pid] = {"en": p["en"], "ja": None, "team": p["team"], "v": filled, "q": q}
    return {"dates": out_dates, "players": players}, dates[0]


def top_ever(data, n):
    s = set()
    for di in range(len(data["dates"])):
        q = sorted((pid for pid, p in data["players"].items() if p["q"][di]), key=lambda x: -data["players"][x]["v"][di])
        s.update(q[:n])
    return s


def wikidata_ja(name):
    """Wikidata で日本語ラベルを引く。description に「バスケットボール選手」を含むヒットだけ採る"""
    q = urllib.parse.urlencode({"action": "wbsearchentities", "search": name, "language": "en", "uselang": "ja",
                                "type": "item", "limit": 7, "format": "json"})
    try:
        d = get(f"https://www.wikidata.org/w/api.php?{q}", tries=2)
    except Exception as e:  # noqa: BLE001
        log(f"  Wikidata 取得失敗 {name}: {e}")
        return None
    for h in d.get("search", []):
        desc = h.get("description") or ""
        label = (h.get("display") or {}).get("label", {})
        if "バスケットボール選手" in desc and label.get("language") == "ja" and re.search(r"[ァ-ヶ]", label.get("value", "")):
            return label["value"]
    return None


def attach_names(data, state_dir, use_wikidata=True):
    """名前の優先順: players_kana.json（本番の辞書・Wikipedia 由来）→ race_names_ja.json（デモで確認した種）
    → state の race_names_ja.json（前回 Wikidata で引けたもの）→ Wikidata。無ければ英語名のまま"""
    pk = json.load(open(os.path.join(HERE, "players_kana.json"), encoding="utf-8"))["players"]
    dicts = [{norm_name(k): v["kana"] for k, v in pk.items() if v.get("kana")}]
    seed = json.load(open(os.path.join(HERE, "race_names_ja.json"), encoding="utf-8"))["names"]
    dicts.append({norm_name(k): v for k, v in seed.items()})
    learned_path = os.path.join(state_dir, "race_names_ja.json")
    learned = json.load(open(learned_path, encoding="utf-8")) if os.path.exists(learned_path) else {}
    dicts.append({norm_name(k): v for k, v in learned.items()})
    need = top_ever(data, NAME_TOP)
    missing, how = [], collections.Counter()
    for pid, p in data["players"].items():
        k = norm_name(p["en"])
        for i, dic in enumerate(dicts):
            if k in dic:
                p["ja"] = dic[k]
                how[["players_kana", "race_names_ja", "learned"][i]] += 1
                break
        if p["ja"] is None and pid in need:
            ja = wikidata_ja(p["en"]) if use_wikidata else None
            if ja:
                p["ja"] = ja
                learned[p["en"]] = ja
                how["wikidata"] += 1
            else:
                missing.append(p["en"])
    json.dump(learned, open(learned_path, "w"), ensure_ascii=False, indent=1)
    return sorted(missing), dict(how)


def build(state_dir, today_et=None, force=False, use_wikidata=True):
    """データ更新→ src/race-data-v2.json と src/race-meta.json を書く → meta を返す（新しい日が無ければ None）"""
    os.makedirs(state_dir, exist_ok=True)
    gl, through, changed = update_gamelog(state_dir, today_et)
    if not through:
        log("レギュラーシーズンの試合がまだ無い")
        return None
    if not changed and not force:
        log(f"新しい日が無い（最終日 {through}）")
        return None
    data, opening = aggregate(gl)
    keep = top_ever(data, KEEP_TOP)
    data["players"] = {pid: p for pid, p in data["players"].items() if pid in keep}
    last = len(data["dates"]) - 1
    qual_last = [pid for pid, p in data["players"].items() if p["q"][last]]
    if len(qual_last) < 10:
        raise SystemExit(f"検算NG: 最終日の規定到達が10人未満（{len(qual_last)}）")
    missing, how = attach_names(data, state_dir, use_wikidata)
    order = sorted(qual_last, key=lambda x: -data["players"][x]["v"][last])
    meta = {
        "season": gl["season"],
        "opening": opening,
        "display_start": data["dates"][0],
        "data_through": through,
        "days": len(data["dates"]),
        "players": len(data["players"]),
        "games": sum(len(v["games"]) for v in gl["days"].values()),
        "names_missing": missing,
        "names_source": how,
        "leaders_final": [{"en": data["players"][p]["en"], "ja": data["players"][p]["ja"],
                           "team": data["players"][p]["team"], "ppg": data["players"][p]["v"][last]} for p in order[:10]],
        "built_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    }
    json.dump(data, open(os.path.join(SRC, "race-data-v2.json"), "w"), ensure_ascii=False, separators=(",", ":"))
    json.dump(meta, open(os.path.join(SRC, "race-meta.json"), "w"), ensure_ascii=False, indent=1)
    log(f"データ: {meta['display_start']}〜{through}（{meta['days']}日・{meta['players']}人）・"
        f"名前 {how}・未登録 {missing}")
    return meta


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--state-dir", required=True)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    print(json.dumps(build(a.state_dir, force=a.force), ensure_ascii=False, indent=1))
