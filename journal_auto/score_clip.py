#!/usr/bin/env python3
"""得点の型 V2（試合映像が背景）の背景 clip を Mac で用意する（スコアリール正本: journal_video/スコアリール_ルール.md）。

2026-12-06 クリス選択「案1 全自動」「取れない日＝今の写真版で出す」。
YouTube はデータセンターIP（GitHub Actions）だとサインインを求めるため、取得〜判定は Mac（自宅IP）で行う。
ここが clip を作れなかった記事は score_clips/<id>.json を書かない → video_input.py が従来の写真版で作る。

    python3 journal_auto/score_clip.py 1322            # 記事 1322 の clip を作る
    python3 journal_auto/score_clip.py 1322 --work DIR # 作業フォルダ（元動画・コマ）を指定

流れ（正本の番号）:
  1. ESPN: 記事の日付±で試合を探し、本人（名前と得点が一致）・本人の得点プレー（FG）一覧を得る（R7 の前提・R9-a）
  2. YouTube 検索（yt-dlp）: NBA／チーム公式チャンネルの「本人の単独ハイライト」だけ（R8・R9-b）。全試合ハイライトは使わない
  3. 取得 → 場面の切れ目（scene>0.12）→ 場面ごとに中継スコアバーを OCR（tesseract）
     スコアバーが映る場面＝上からの中継アングル → 使わない（R1・R9-d）。スコアバーの無いリプレイ場面だけ使う
  4. 2秒以上の場面だけ（R6）・元動画の切れ目の手前で終える（R2・R3 の近似）・等速のまま（自分でスローを足さない）
  5. 縦 1080x1920・30fps に切り出し（横位置は動きの重心）→ freezedetect・隣コマ差・場面長・焼き込み文字OCR を測る
機械で判定できないもの（アングルの種類・本人か・リング通過・プレー終わり）は "unverified" に書き、合格にしない。
"""

import argparse, datetime as dt, json, os, re, shutil, subprocess, sys, tempfile, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
QUEUE = os.path.join(HERE, "ig_queue.json")
OUT_DIR = os.path.join(HERE, "score_clips")
API = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
UA = "curl/8.4.0"  # score_scan.py と同じ（ESPN は Mozilla 系 UA に 403 を返すことがある）
FPS = 30
W, H = 1080, 1920
SCENE = 0.12           # 正本チェック表 R6 と同じ閾値
MIN_SHOT = 2.0         # R6
TRIM = 0.10            # 切れ目の前後のぼやけ・ディゾルブを避けて内側を使う（秒）
MAX_TOTAL = 10.0       # clip の長さの上限（秒）
MIN_TOTAL = 7.0        # これより短い clip は作らない（スタッツ 3.6秒〜・ロゴ 約6.25秒〜が出きる前に終わる。見本は 8.3〜13.3秒）
MAX_VIDEO_SEC = 420    # 本人ハイライトの長さ上限（全試合ハイライト 9〜18分を除く）

# 公式チャンネル（R9-b）。NBA 本体と 30 チームの YouTube チャンネル名
OFFICIAL = {"NBA", "Atlanta Hawks", "Boston Celtics", "Brooklyn Nets", "Charlotte Hornets", "Chicago Bulls",
            "Cleveland Cavaliers", "Dallas Mavericks", "Denver Nuggets", "Detroit Pistons",
            "Golden State Warriors", "Houston Rockets", "Indiana Pacers", "LA Clippers", "Los Angeles Clippers",
            "Los Angeles Lakers", "Memphis Grizzlies", "Miami HEAT", "Miami Heat", "Milwaukee Bucks",
            "Minnesota Timberwolves", "New Orleans Pelicans", "New York Knicks", "Oklahoma City Thunder",
            "Orlando Magic", "Philadelphia 76ers", "Phoenix Suns", "Portland Trail Blazers", "Sacramento Kings",
            "San Antonio Spurs", "Toronto Raptors", "Utah Jazz", "Washington Wizards"}
# 中継スコアバーの手がかり（試合時計 11:23 / 4.5、ピリオド表記）
CLOCK = re.compile(r"\b\d{1,2}:\d{2}\b|\b(1ST|2ND|3RD|4TH|OT)\b|\b\d{1,2}\.\d\b")


def log(msg):
    print(msg, flush=True)


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


class NoClip(Exception):
    """clip を作れない（＝写真版で出す）"""


# ---------------- 1. ESPN ----------------
def find_game(item):
    v = item["video"]
    want, pts = v["player"].strip().upper(), v["points"]
    base = dt.date.fromisoformat(item["date"][:10])
    for back in (1, 0, 2):  # 記事は日本時間。米国の試合日は前日が多い
        day = base - dt.timedelta(days=back)
        sb = get(f"{API}/scoreboard?dates={day:%Y%m%d}")
        for ev in sb.get("events", []):
            if ev["status"]["type"].get("name") != "STATUS_FINAL":
                continue
            d = get(f"{API}/summary?event={ev['id']}")
            for block in d.get("boxscore", {}).get("players", []):
                labels = block["statistics"][0]["labels"]
                for a in block["statistics"][0]["athletes"]:
                    ath = a["athlete"]
                    if ath["displayName"].upper() != want or not a.get("stats"):
                        continue
                    st = dict(zip(labels, a["stats"]))
                    if str(st.get("PTS")) != str(pts):
                        continue
                    comp = d["header"]["competitions"][0]
                    opp = next(c for c in comp["competitors"] if c["team"]["id"] != block["team"]["id"])
                    me = next(c for c in comp["competitors"] if c["team"]["id"] == block["team"]["id"])
                    plays = [p for p in d.get("plays", [])
                             if p.get("scoringPlay") and p.get("scoreValue", 0) >= 2
                             and p.get("text", "").startswith(ath["displayName"] + " makes")]
                    return {"event": ev["id"], "date_et": day.isoformat(), "player": ath["displayName"],
                            "athlete_id": ath["id"], "jersey": ath.get("jersey"),
                            "team": me["team"]["displayName"], "opponent": opp["team"]["displayName"],
                            "opponent_name": opp["team"].get("name", ""),
                            "plays": [{"period": p["period"]["number"], "clock": p["clock"]["displayValue"],
                                       "type": p["type"]["text"], "text": p["text"]} for p in plays]}
    raise NoClip(f"ESPN で試合が見つからない（{want} {pts}点・{base}±2日）")


# ---------------- 2. 公式動画を探す ----------------
def date_words(day):
    d = dt.date.fromisoformat(day)
    return {f"{d:%B} {d.day}, {d.year}", f"{d:%b}. {d.day}, {d.year}", f"{d:%b} {d.day}, {d.year}",
            f"{d.month}/{d.day}/{d.year}", f"{d.month}/{d.day}/{d:%y}", f"{d.month}.{d.day}.{d:%y}"}


def search_official(game):
    last = game["player"].split()[-1].lower()
    days = date_words(game["date_et"])
    qs = [f"{game['player']} highlights {game['opponent_name']}",
          f"{game['player']} highlights {sorted(days)[0]}"]
    seen, found = set(), []
    for q in qs:
        r = run(["yt-dlp", "--flat-playlist", "--print",
                 "%(id)s\t%(channel)s\t%(duration)s\t%(title)s", f"ytsearch15:{q}"], timeout=180)
        for line in r.stdout.splitlines():
            parts = line.split("\t", 3)
            if len(parts) < 4 or parts[0] in seen:
                continue
            vid, ch, dur, title = parts
            seen.add(vid)
            tl = title.lower()
            why = []
            if ch not in OFFICIAL:
                why.append("公式でない")
            if last not in tl:
                why.append("題に本人の名前なし")
            if "full game" in tl or "game recap" in tl:
                why.append("全試合ハイライト")
            if not any(w.lower() in tl for w in days):
                why.append("題に試合日なし")
            try:
                if float(dur) > MAX_VIDEO_SEC:
                    why.append(f"長すぎ{dur}s")
            except ValueError:
                why.append("長さ不明")
            found.append({"id": vid, "channel": ch, "title": title, "duration": dur, "reject": why})
    ok = [f for f in found if not f["reject"]]
    # NBA 本体よりチーム公式を先（チーム公式の単独ハイライトは本人の場面だけで組まれていることが多い）。未検証の順位付け
    ok.sort(key=lambda f: (f["channel"] == "NBA", -float(f["duration"])))
    return ok, found


# ---------------- 3. 取得と場面の判定 ----------------
def probe(path):
    r = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=width,height,r_frame_rate:format=duration", "-of", "json", path])
    j = json.loads(r.stdout)
    s = j["streams"][0]
    num, den = s["r_frame_rate"].split("/")
    return int(s["width"]), int(s["height"]), float(num) / float(den), float(j["format"]["duration"])


def download(vid, work):
    out = os.path.join(work, f"src_{vid}.mp4")
    if not os.path.exists(out):
        r = run(["yt-dlp", "-f", "bv*[height<=1080][ext=mp4]/bv*[height<=1080]", "--no-playlist",
                 "-o", out, f"https://www.youtube.com/watch?v={vid}"], timeout=900)
        if r.returncode != 0 or not os.path.exists(out):
            raise NoClip(f"取得失敗 {vid}: {r.stderr.strip()[-300:]}")
    return out


def scene_cuts(path, dur):
    r = run(["ffmpeg", "-hide_banner", "-i", path, "-vf",
             f"scale=480:-2,select='gt(scene,{SCENE})',showinfo", "-an", "-f", "null", "-"], timeout=900)
    ts = [float(m) for m in re.findall(r"pts_time:([\d.]+)", r.stderr)]
    cuts = [0.0] + [t for t in ts if t > 0.05] + [dur]
    shots = []
    for a, b in zip(cuts, cuts[1:]):
        if b - a > 0.05:
            shots.append([round(a, 3), round(b, 3)])
    return shots


def grab(path, t, out, vf=None):
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{t:.3f}", "-i", path, "-frames:v", "1"]
    if vf:
        cmd += ["-vf", vf]
    run(cmd + [out])
    return os.path.exists(out)


def ocr(png, psm=11):
    r = run(["tesseract", png, "-", "--psm", str(psm)])
    return r.stdout


def scorebar_in(path, shot, work, tag):
    """場面の 25/50/75% のコマで、画面の下 25% と上 15% を OCR。中継スコアバー（時計・ピリオド）があれば True"""
    a, b = shot
    hits = []
    for k, frac in enumerate((0.25, 0.5, 0.75)):
        t = a + (b - a) * frac
        for name, vf in (("bot", "crop=iw:ih*0.25:0:ih*0.75,scale=iw*2:-2"), ("top", "crop=iw:ih*0.15:0:0,scale=iw*2:-2")):
            png = os.path.join(work, f"ocr_{tag}_{k}_{name}.png")
            if grab(path, t, png, vf):
                txt = ocr(png)
                if CLOCK.search(txt.upper()):
                    hits.append(f"{t:.2f}s {name}: {' '.join(txt.split())[:60]}")
    return hits


def motion_cx(path, shot, src_w, src_h):
    """場面の動きの重心（横位置）。縦切り出しの中心に使う（人物の追従はしない＝未検証の近似）"""
    import numpy as np
    a, b = shot
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{a + TRIM:.3f}", "-to",
                        f"{b - TRIM:.3f}", "-i", path, "-vf", "fps=6,scale=192:108,format=gray", "-f", "rawvideo", "-"],
                       capture_output=True)
    fr = np.frombuffer(r.stdout, np.uint8)
    n = fr.size // (192 * 108)
    if n < 2:
        return src_w / 2
    fr = fr[: n * 192 * 108].reshape(n, 108, 192).astype(np.float32)
    d = np.abs(np.diff(fr, axis=0)).mean(axis=(0, 1))  # 列ごとの動き
    if d.sum() <= 0:
        return src_w / 2
    cx = float((d * np.arange(192)).sum() / d.sum()) / 192 * src_w
    half = src_h * 9 / 16 / 2
    return min(max(cx, half), src_w - half)


def pick_shots(shots, flags):
    """スコアバーの無い 2秒以上の場面が続く塊を選ぶ。1つの塊＝1プレーのリプレイ（近似・未検証）"""
    groups, cur = [], []
    for i, (s, f) in enumerate(zip(shots, flags)):
        usable = not f and (s[1] - s[0] - 2 * TRIM) >= MIN_SHOT
        if usable:
            cur.append(i)
        else:
            if cur:
                groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    best = None
    for g in groups:
        tot = sum(shots[i][1] - shots[i][0] - 2 * TRIM for i in g)
        if tot < MIN_TOTAL:
            continue
        # 長すぎる塊は頭の場面を落とす（最後＝決まった後の場面を残す）
        while len(g) > 1 and tot > MAX_TOTAL:
            tot -= shots[g[0]][1] - shots[g[0]][0] - 2 * TRIM
            g = g[1:]
        if tot > MAX_TOTAL:
            continue
        key = (len(g), tot)
        if best is None or key > best[0]:
            best = (key, g, tot)
    return (best[1], best[2]) if best else (None, 0)


def build_clip(path, shots, idx, cxs, src_w, src_h, out):
    cw = round(src_h * 9 / 16 / 2) * 2
    parts, n = [], 0
    for k, i in enumerate(idx):
        a, b = shots[i][0] + TRIM, shots[i][1] - TRIM
        x = int(round(cxs[i] - cw / 2))
        parts.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS,"
                     f"crop={cw}:{src_h}:{x}:0,scale={W}:{H}:flags=lanczos,fps={FPS},setsar=1[v{k}]")
        n += 1
    fc = ";".join(parts) + ";" + "".join(f"[v{k}]" for k in range(n)) + f"concat=n={n}:v=1:a=0[out]"
    r = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", path, "-filter_complex", fc,
             "-map", "[out]", "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", "-r", str(FPS), out], timeout=900)
    if r.returncode != 0:
        raise NoClip(f"切り出し失敗: {r.stderr[-300:]}")


# ---------------- 4. clip の機械チェック ----------------
def nb_frames(path):
    r = run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
             "stream=nb_read_frames", "-of", "csv=p=0", path])
    return int(r.stdout.strip())


def freeze_count(path):
    r = run(["ffmpeg", "-hide_banner", "-i", path, "-vf", "freezedetect=n=0.001:d=0.1", "-an", "-f", "null", "-"])
    return len(re.findall(r"freeze_start", r.stderr))


def min_frame_diff(path):
    import numpy as np
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", path, "-vf",
                        "scale=270:480,format=gray", "-f", "rawvideo", "-"], capture_output=True)
    fr = np.frombuffer(r.stdout, np.uint8)
    n = fr.size // (270 * 480)
    fr = fr[: n * 270 * 480].reshape(n, 480, 270).astype(np.float32)
    d = np.abs(np.diff(fr, axis=0)).mean(axis=(1, 2))
    return int((d < 0.3).sum()), float(d.min()) if d.size else 0.0


def clip_segments(path):
    dur = probe(path)[3]
    return [round(b - a, 3) for a, b in scene_cuts(path, dur)]


def burned_text(path, work, dur):
    """焼き込み字幕（文章の帯）の有無。1秒おきのコマを OCR（tsv）し、同じ行に確信度85以上・4文字以上の英字の語が
    3つ以上並んだコマを記録する。観客の看板・コートのロゴのような単語1〜2個は数えない（閾値は未検証の近似）"""
    hits = []
    t = 0.3
    while t < dur:
        png = os.path.join(work, f"clipocr_{t:.1f}.png")
        if grab(path, t, png):
            r = run(["tesseract", png, "-", "--psm", "11", "tsv"])
            lines = {}
            for row in r.stdout.splitlines()[1:]:
                c = row.split("\t")
                if len(c) < 12:
                    continue
                try:
                    conf = float(c[10])
                except ValueError:
                    continue
                w = c[11].strip()
                if conf >= 85 and re.fullmatch(r"[A-Za-z']{4,}", w):
                    lines.setdefault((c[2], c[3], c[4]), []).append(w)
            for ws in lines.values():
                if len(ws) >= 3:
                    hits.append(f"{t:.1f}s: {' '.join(ws[:8])}")
        t += 1.0
    return hits


def make(aid, work=None):
    aid = str(aid).zfill(3)
    item = next((it for it in json.load(open(QUEUE, encoding="utf-8"))["items"] if it["id"] == aid), None)
    if not item or (item.get("video") or {}).get("template") != "score":
        raise NoClip(f"{aid} は得点型の記事でない")
    work = work or tempfile.mkdtemp(prefix=f"score_clip_{aid}_")
    os.makedirs(work, exist_ok=True)
    rec = {"id": aid, "slug": item["slug"], "made_at": dt.datetime.now().isoformat(timespec="seconds")}
    game = find_game(item)
    rec["game"] = {k: game[k] for k in ("event", "date_et", "player", "athlete_id", "jersey", "team", "opponent")}
    rec["game"]["espn"] = f"https://www.espn.com/nba/game/_/gameId/{game['event']}"
    rec["game"]["made_fg"] = [f"{p['period']}Q {p['clock']} {p['type']}" for p in game["plays"]]
    log(f"[{aid}] {game['player']} {game['date_et']} vs {game['opponent']} event {game['event']} FG成功 {len(game['plays'])}")
    if not game["plays"]:
        raise NoClip("本人の FG 成功が ESPN の記録に無い（R7 を満たせない）")
    cands, allv = search_official(game)
    rec["search"] = allv
    if not cands:
        err = NoClip("公式の本人単独ハイライト（題に名前と試合日）が見つからない")
        err.rec = rec
        raise err
    last_err = None
    for c in cands[:2]:
        try:
            src = download(c["id"], work)
            sw, sh, sfps, sdur = probe(src)
            shots = scene_cuts(src, sdur)
            flags, ocrlog = [], {}
            for i, s in enumerate(shots):
                long_enough = (s[1] - s[0] - 2 * TRIM) >= MIN_SHOT
                hits = scorebar_in(src, s, work, f"{c['id']}_{i}") if long_enough else []
                flags.append(bool(hits))
                if hits:
                    ocrlog[i] = hits
            idx, tot = pick_shots(shots, flags)
            log(f"  {c['channel']} 「{c['title']}」 {sw}x{sh} {sfps:.2f}fps {sdur:.1f}s 場面{len(shots)} "
                f"スコアバーあり{sum(flags)} → 採用 {idx} {tot:.2f}s")
            if not idx:
                raise NoClip(f"スコアバーの無い 2秒以上の場面が続く塊（合計{MIN_TOTAL}秒以上）が無い")
            if sh < 1080:
                raise NoClip(f"元動画が {sh}p（1080p 未満は使わない）")
            cxs = {i: motion_cx(src, shots[i], sw, sh) for i in idx}
            clip = os.path.join(work, f"clip_{aid}.mp4")
            build_clip(src, shots, idx, cxs, sw, sh, clip)
            frames = nb_frames(clip)
            seg = clip_segments(clip)
            fz = freeze_count(clip)
            same, dmin = min_frame_diff(clip)
            txt = burned_text(clip, work, frames / FPS)
            checks = {
                "frames": frames, "seconds": round(frames / FPS, 3),
                "segments_sec": seg, "R6_all_ge_2s": all(x >= MIN_SHOT for x in seg),
                "R5a_freezedetect": fz, "R5b_same_frames": same, "R5b_min_diff": round(dmin, 3),
                "R9d_scorebar_ocr_in_used_shots": 0,
                "burned_text_ocr": txt,
            }
            ok = checks["R6_all_ge_2s"] and fz == 0 and same == 0 and not txt
            rec.update({
                "ok": ok, "clip": clip,
                "source": {"url": f"https://www.youtube.com/watch?v={c['id']}", "channel": c["channel"],
                           "title": c["title"], "size": f"{sw}x{sh}", "fps": round(sfps, 3)},
                "shots_used": [{"src_from": round(shots[i][0] + TRIM, 3), "src_to": round(shots[i][1] - TRIM, 3),
                                "crop_cx": round(cxs[i])} for i in idx],
                "shots_all": shots, "scorebar_ocr": ocrlog, "speed": "等速（setpts の速度変更なし）",
                "checks": checks,
                "unverified": [
                    "R1 アングルの種類（下から/床/ゴール下/ファントム）: スコアバーの無いリプレイ場面を使っただけで種類は判定していない",
                    "R2/R3 プレーが終わってから切れているか: 元動画の場面の切れ目の手前で止めた（近似）",
                    "R4 元動画に入っているスローが決まる所だけか: 判定していない（自分ではスローを足さない）",
                    "R7 本人の得点でボールがリングを通る瞬間が見えるか: 判定していない",
                    "R8 主役が本人か: 公式の本人単独ハイライトだけを使う（題で判定）。場面ごとの背番号は見ていない",
                    "縦切り出しの横位置: 動きの重心（人物の追従ではない）",
                ],
            })
            if not ok:
                raise NoClip(f"clip の機械チェック不合格: {checks}")
            return rec
        except NoClip as e:
            last_err = e
            rec.setdefault("rejected", []).append({"id": c["id"], "why": str(e)[:300]})
            log(f"  ✗ {c['id']}: {e}")
    err = NoClip(str(last_err))
    err.rec = rec  # 探した結果・不採用の理由も記録に残す
    raise err


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="+")
    ap.add_argument("--work")
    ap.add_argument("--out-dir", default=OUT_DIR)
    a = ap.parse_args()
    os.makedirs(a.out_dir, exist_ok=True)
    for aid in a.ids:
        aid = str(aid).zfill(3)
        path = os.path.join(a.out_dir, f"{aid}.json")
        try:
            rec = make(aid, os.path.join(a.work, aid) if a.work else None)
        except NoClip as e:
            rec = dict(getattr(e, "rec", None) or {"id": aid})
            rec.update({"ok": False, "why": str(e)[:500]})
            log(f"[{aid}] clip なし → 写真版: {e}")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=2)
            f.write("\n")
        log(f"[{aid}] → {path} ok={rec.get('ok')}")


if __name__ == "__main__":
    main()
