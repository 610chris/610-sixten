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

2026-12-07 #36c 場面選びの弾く条件（judge_shot。各条件 True/False/None＝判定できない）:
  - 2秒未満 → 弾く（R6）
  - 中継スコアバー（0.5秒おき OCR）・中継グラフィック（上下の帯に動かない輪郭）→ 弾く（R9-d）
  - アングル（R1）: 顔が十分な大きさで映らない＝上からの引き・真上の疑い → 弾く。映っても 4種のどれかは None
  - 本人照合（R8）: ESPN の顔写真と SFace で照合（照合だけに使い画面には出さない）。一致しなければ None
  - 得点でボールがリングを通る（R7）・プレーが終わってから切れているか（R2・R3）: None（機械で判定できない）
  STRICT（既定）は None も満たさない扱い → 条件を満たす場面が足りない → 写真版（メイン指示 #36c）。
  SCORE_CLIP_LENIENT=1 で None を通す（参考用。書き出しの判断はメイン）。各場面の判定は rec["shots_judged"]。
  SCORE_CLIP_REP_DIR を指定すると場面ごとの代表コマ（真ん中）を png で残す。
"""

import argparse, datetime as dt, json, os, re, shutil, subprocess, sys, tempfile, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
# Mac の定期実行（reels_sync_local.sh）は手元の checkout が古いことがあるので、origin/main の ig_queue.json を
# 書き出して SCORE_CLIP_QUEUE で渡す
QUEUE = os.environ.get("SCORE_CLIP_QUEUE") or os.path.join(HERE, "ig_queue.json")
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
                            "team_id": me["team"]["id"], "start": comp.get("date") or ev.get("date"),
                            "team_name": me["team"].get("name", ""),
                            "opponent_name": opp["team"].get("name", ""),
                            "abbrs": [me["team"].get("abbreviation", ""), opp["team"].get("abbreviation", "")],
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


# ---------------- 3b. 場面ごとの弾く条件（2026-12-07 #36c） ----------------
# 各条件は True=満たす / False=満たさない / None=機械で判定できない。
# STRICT（既定）では None も「満たさない」扱い＝条件を満たす場面が足りない → 写真版（メイン指示 #36c）。
STRICT = os.environ.get("SCORE_CLIP_LENIENT") != "1"
sys.path.insert(0, HERE)
import score_detect  # noqa: E402  判定モデル（#38）
import score_hide  # noqa: E402  中継スコアバーを消して使う（2026-12-07）
import score_alt  # noqa: E402  公式 TikTok / Shorts の単発（#36d）
HIDE = os.environ.get("SCORE_HIDE_OFF") != "1"
DETECT = score_detect.available() and os.environ.get("SCORE_DETECT_OFF") != "1"
ALT = os.environ.get("SCORE_ALT_OFF") != "1"   # #36d 公式 TikTok / Shorts の単発（score_alt.py）
JUDGE_VER = "v6"       # 判定キャッシュの版（v3: #38 で判定モデル／v4: 枠寄せ・アングル閾値 0.47/0.50／v5: 決まる瞬間のアングル／v6: 決まる瞬間 0.25秒前〜0.75秒後・リング幅）
FACE_MODELS = os.environ.get("SCORE_FACE_MODELS", os.path.expanduser(
    "~/Desktop/my-ai-agent/.claude/skills/video-analysis/models"))
SFACE_COS = 0.363      # OpenCV SFace の公式の一致の線（cosine）
FACE_MIN_H = 0.04      # 顔の高さがフレーム高のこの割合未満しか映らない場面＝引き/真上の疑い（近似）
_face = {}


def _face_models():
    import cv2
    if "det" not in _face:
        yn = os.path.join(FACE_MODELS, "face_detection_yunet_2023mar.onnx")
        sf = os.path.join(FACE_MODELS, "face_recognition_sface_2021dec.onnx")
        if not (os.path.exists(yn) and os.path.exists(sf)):
            _face["det"] = _face["rec"] = None
        else:
            _face["det"] = cv2.FaceDetectorYN.create(yn, "", (320, 320), 0.7, 0.3, 5000)
            _face["rec"] = cv2.FaceRecognizerSF.create(sf, "")
    return _face["det"], _face["rec"]


def _faces(img):
    det, rec = _face_models()
    if det is None:
        return []
    h, w = img.shape[:2]
    det.setInputSize((w, h))
    _, f = det.detect(img)
    return [] if f is None else list(f)


def ref_face(game, work):
    """本人照合の基準: ESPN の本人の顔写真（照合にだけ使う・画面には出さない＝R9-c の対象外）。取れなければ None"""
    import cv2, numpy as np
    det, rec = _face_models()
    if det is None or not game.get("athlete_id"):
        return None, "顔照合モデルが無い／ESPN の選手IDが無い"
    p = os.path.join(work, f"ref_{game['athlete_id']}.png")
    try:
        if not os.path.exists(p):
            req = urllib.request.Request(
                f"https://a.espncdn.com/i/headshots/nba/players/full/{game['athlete_id']}.png", headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=30) as r, open(p, "wb") as f:
                f.write(r.read())
        im = cv2.imread(p, cv2.IMREAD_UNCHANGED)
        if im is not None and im.ndim == 3 and im.shape[2] == 4:
            a = im[:, :, 3:4].astype(np.float32) / 255
            im = (im[:, :, :3] * a + 255 * (1 - a)).astype(np.uint8)
        fs = _faces(im) if im is not None else []
        if not fs:
            return None, "ESPN の顔写真で顔が見つからない"
        fs.sort(key=lambda f: -f[2] * f[3])
        return rec.feature(rec.alignCrop(im, fs[0])), p
    except Exception as e:  # noqa: BLE001
        return None, f"ESPN の顔写真を取れない: {e}"


def _frames(path, a, b, step):
    import cv2
    cap = cv2.VideoCapture(path)
    t = a
    while t < b:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, fr = cap.read()
        if ok:
            yield t, fr
        t += step
    cap.release()


def static_graphic(path, shot):
    """上15%・下25% の帯に「動かない輪郭」（中継グラフィックの特徴）が中段より明らかに多いか。
    固定カメラの背景でも出るので、出たら弾く側に倒す（保守的）"""
    import cv2, numpy as np
    a, b = shot[0] + TRIM, shot[1] - TRIM
    fr = [cv2.cvtColor(cv2.resize(f, (480, 270)), cv2.COLOR_BGR2GRAY).astype(np.float32)
          for _, f in _frames(path, a, b, max((b - a) / 8, 0.2))]
    if len(fr) < 3:
        return 0.0, 0.0, False
    st = np.stack(fr)
    sd = st.std(axis=0)
    gx = cv2.Sobel(st.mean(axis=0), cv2.CV_32F, 1, 0)
    gy = cv2.Sobel(st.mean(axis=0), cv2.CV_32F, 0, 1)
    edge = (np.hypot(gx, gy) > 120) & (sd < 4)
    band = np.concatenate([edge[:40].ravel(), edge[202:].ravel()]).mean()
    mid = edge[80:190].mean()
    return round(float(band), 4), round(float(mid), 4), bool(band > 0.004 and band > 3 * mid)


def scorebar_dense(path, shot, work, tag):
    """場面の頭から終わりまで 0.5秒おきに、下25%・上15% を OCR（中継スコアバーが途中から出る場面も拾う）"""
    a, b = shot[0] + TRIM, shot[1] - TRIM
    hits, t, k = [], a, 0
    while t < b:
        for name, vf in (("bot", "crop=iw:ih*0.25:0:ih*0.75,scale=iw*2:-2"), ("top", "crop=iw:ih*0.15:0:0,scale=iw*2:-2")):
            png = os.path.join(work, f"ocr_{tag}_{k}_{name}.png")
            if grab(path, t, png, vf):
                txt = ocr(png)
                if CLOCK.search(txt.upper()):
                    hits.append(f"{t:.2f}s {name}: {' '.join(txt.split())[:60]}")
        t += 0.5
        k += 1
    return hits


STRONG_CLOCK = re.compile(r"\b\d{1,2}:\d{2}\b")


def scorebar_verdict(hits):
    """OCR の当たりから中継スコアバーありと決める（#38）。時計 11:23 形式は1回で、OT/1ST/4.5 など短い手がかり
    だけの時は2回以上（別の時刻）で「あり」。ノイズから1回だけ拾った「OT」（1316 s16）で弾かないため"""
    strong = [h for h in hits if STRONG_CLOCK.search(h.split(": ", 1)[-1])]   # h = "46.74s bot: 本文"
    times = {h.split("s ")[0] for h in hits}
    return bool(strong) or len(times) >= 2


def judge_shot(path, shot, ref, work, tag, rep_png=None, src_wh=None):
    """1場面の判定。conds の各値 True/False/None と、弾いた理由 reasons を返す"""
    import cv2
    a, b = shot
    length = round(b - a - 2 * TRIM, 3)
    j = {"src_from": a, "src_to": b, "usable_sec": length, "conds": {}, "reasons": [], "values": {}}
    c = j["conds"]
    c["len_2s"] = length >= MIN_SHOT
    if not c["len_2s"]:
        j["reasons"].append(f"2秒未満（{length}s）")
    if rep_png:
        grab(path, (a + b) / 2, rep_png, "scale=640:-2")
        j["rep_png"] = rep_png
    if not c["len_2s"]:  # 短い場面は他の条件を測らない（どのみち使わない）
        j["ok"] = j["ok_lenient"] = False
        return j
    hits = scorebar_dense(path, shot, work, tag)
    band, mid, gfx = static_graphic(path, shot)
    j["values"].update({"scorebar_ocr": hits, "static_edge_band": band, "static_edge_mid": mid})
    sb = scorebar_verdict(hits)
    c["no_broadcast_gfx"] = not sb and not gfx
    if sb:
        j["reasons"].append("中継スコアバー（時計・ピリオドを OCR）")
    if gfx:
        j["reasons"].append(f"中継グラフィックの疑い（帯の動かない輪郭 {band} ＞ 中段 {mid}×3）")
    # 顔: 大きさ（アングルの近似）と本人照合
    det, rec = _face_models()
    hmax, best, nfr, nface = 0.0, -1.0, 0, 0
    if det is not None:
        for t, fr in _frames(path, a + TRIM, b - TRIM, 0.25):
            nfr += 1
            fs = _faces(fr)
            nface += bool(fs)
            for f in fs:
                hmax = max(hmax, float(f[3]) / fr.shape[0])
                if ref is not None and f[3] >= 24:
                    s = rec.match(ref, rec.feature(rec.alignCrop(fr, f)), cv2.FaceRecognizerSF_FR_COSINE)
                    best = max(best, float(s))
    j["values"].update({"face_frames": f"{nface}/{nfr}", "face_max_h": round(hmax, 3),
                        "self_cos_max": round(best, 3) if best > -1 else None})
    # R1 アングル・R7 リング通過・R2/R3 プレーの終わり: 判定モデル score_detect.py（#38）
    det_r = None
    if DETECT and src_wh:
        cx = motion_cx(path, shot, *src_wh)
        det_r = score_detect.judge(path, a + TRIM, b - TRIM, cx, *src_wh)
        j["detect"] = det_r
    if det_r is None:
        c["angle_4types"] = None
        j["reasons"].append("アングル: 判定モデル（score_detect）が使えず判定できない")
    else:
        c["angle_4types"] = det_r["angle"]
        if det_r["angle"] is False:
            j["reasons"].append(f"アングル: 上からの引き/真上（CLIP の真上・引き側 場面 {det_r['angle_ng']}（≥{score_detect.ANGLE_NG}で❌）"
                                f"・決まる瞬間 {det_r.get('angle_pass_ng')}（≥{score_detect.ANGLE_PASS_NG}で❌））")
        elif det_r["angle"] is None:
            j["reasons"].append(f"アングル: 判定不可（CLIP の真上・引き側 {det_r['angle_ng']} が {score_detect.ANGLE_OK}〜{score_detect.ANGLE_NG} の間）")
    # R8 本人照合（顔）。背番号は OCR で読めた例がないので使わない
    if ref is None or det is None:
        c["self"] = None
        j["reasons"].append("本人照合: 基準の顔が無く判定できない")
    elif best >= SFACE_COS:
        c["self"] = True
    else:
        c["self"] = None
        j["reasons"].append(f"本人照合: 本人の顔と一致する顔なし（最大 cos {best:.3f} ＜ {SFACE_COS}）＝確かめられない")
    j["len_raw"] = c["len_2s"]
    return finalize(j)


def finalize(j):
    """判定モデルの結果（j["detect"]）から 得点・プレーの終わり・切る所・ok を決める。キャッシュの判定にも
    毎回かけ直す（切る所の決め方を変えても、重いモデルを回し直さなくてよい）"""
    c, a = j["conds"], j["src_from"]
    if "len_raw" not in j:
        if "detect" not in j:   # 短い場面（モデルを回していない）・判定モデルなし
            return j
        j["len_raw"] = j["usable_sec"] >= MIN_SHOT   # 古いキャッシュ（#38 の途中版）
    c["len_2s"] = j["len_raw"]
    j["reasons"] = [x for x in j["reasons"] if not x.startswith(("得点（", "プレーの終わり", "プレーが終わって", "決まった後で切ると"))]
    j.pop("use_to", None)
    det_r = j.get("detect")
    if det_r is not None:
        det_r.update(score_detect.end_point(det_r.get("pass_in_crop") or [],
                                            a + TRIM, j["src_to"] - TRIM))
    if det_r is None:
        c["score_through_rim"] = None
        j["reasons"].append("得点（ボールがリングを通る）: 判定モデルが使えず判定できない")
        c["ends_after_play"] = None
        j["reasons"].append("プレーが終わってから切れているか: 判定モデルが使えず判定できない")
    else:
        c["score_through_rim"] = det_r["score"]
        if det_r["score"] is not True:
            why = {False: f"リングは見える（{det_r['hoop_seen']:.0%} のコマ）が通過なし",
                   None: ("通過は縦の枠の外" if det_r["passes"] else f"リングがほとんど見えない（{det_r['hoop_seen']:.0%}）")}[det_r["score"]]
            j["reasons"].append(f"得点（ボールがリングを通る）: {why}")
        c["ends_after_play"] = det_r["ends_after_play"]
        if det_r["ends_after_play"] is None:
            j["reasons"].append("プレーの終わり: 枠の中の通過が無いので決まった後で切れるか分からない")
        elif det_r["ends_after_play"] is False:
            j["reasons"].append(f"プレーの終わり: 通過のあと {score_detect.END_MIN}秒続かずに場面が切れる")
        else:
            j["use_to"] = det_r["end_at"]   # 決まって END_AFTER 秒後（または元の切れ目の手前）で切る
            ul = round(det_r["end_at"] - (a + TRIM), 3)
            j["values"]["usable_to_end_at"] = ul
            if ul < MIN_SHOT:
                c["len_2s"] = False
                j["reasons"].append(f"決まった後で切ると2秒未満（{ul}s）")
    j["ok"] = all(v is True for v in c.values()) if STRICT else all(v is not False for v in c.values())
    j["ok_lenient"] = all(v is not False for v in c.values())
    return j


def pick_shots(shots, flags):
    """使える場面（flags=False）が続く塊を選ぶ。1つの塊＝1プレーのリプレイ（近似・未検証）。
    #38 からは判定モデルの無い時（SCORE_DETECT_OFF=1 など）だけ使う"""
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


def pick_made(judged):
    """#38: 条件を全部満たす場面（＝それぞれの場面の中で本人の得点がリングを通り、決まった後で切れる）から、
    元動画の順のまま、合計が MIN_TOTAL〜MAX_TOTAL 秒になる組を選ぶ（長い方を優先・同じなら場面の数が多い方）。
    場面の長さは 頭(切れ目+TRIM)〜use_to（決まって END_AFTER 秒後）。つなぎ目は全部「決まった後」になる（R3）"""
    ok = [(jd["i"], round(jd["use_to"] - (jd["src_from"] + TRIM), 3)) for jd in judged
          if jd.get("ok") and jd.get("use_to")]
    best = None
    n = len(ok)
    for m in range(1, 1 << min(n, 16)):
        sel = [ok[k] for k in range(min(n, 16)) if m >> k & 1]
        tot = sum(L for _, L in sel)
        if MIN_TOTAL <= tot <= MAX_TOTAL:
            key = (round(tot, 2), len(sel))
            if best is None or key > best[0]:
                best = (key, [i for i, _ in sel], tot)
    return (best[1], best[2]) if best else (None, 0)


def self_cos(img, ref):
    """画像（枠の中）に映る顔と本人の顔の一致の最大（cos）。顔なし・基準なしは -1"""
    import cv2
    det, rec = _face_models()
    if det is None or ref is None or img.size == 0:
        return -1.0
    best = -1.0
    for f in _faces(img):
        if f[3] >= 24:
            best = max(best, float(rec.match(ref, rec.feature(rec.alignCrop(img, f)), cv2.FaceRecognizerSF_FR_COSINE)))
    return best


def hide_candidate(jd):
    """中継スコアバー（またはバーと思われる動かない輪郭）だけで落ちた場面か。他の条件は元の枠で全部 True のもの"""
    c = jd["conds"]
    if c.get("no_broadcast_gfx") is not False or not jd.get("use_to"):
        return False
    if any(v is not True for k, v in c.items() if k != "no_broadcast_gfx"):
        return False
    return True


def apply_hide(jd, h):
    """消し方 h（score_hide.plan の結果・ok）を場面の判定に当てた写しを返す"""
    import copy
    j = copy.deepcopy(jd)
    j["detect_before_hide"] = j.get("detect")
    j["detect"] = dict(h["detect"])
    j["conds"]["no_broadcast_gfx"] = True
    j["conds"]["angle_4types"] = h["detect"]["angle"]
    j["conds"]["self"] = True
    j["hide"] = {k: h[k] for k in ("method", "window", "zoom", "upscale", "fill", "bars")}
    j["reasons"] = [x for x in j["reasons"] if not x.startswith(("中継スコアバー", "中継グラフィック"))]
    j["reasons"].append(f"中継スコアバーを消して使う（{h['method']}）")
    return finalize(j)


def build_clip(path, shots, idx, cxs, src_w, src_h, out, ends=None, wins=None, fills=None):
    cw = round(src_h * 9 / 16 / 2) * 2
    parts, n = [], 0
    for k, i in enumerate(idx):
        a, b = shots[i][0] + TRIM, (ends or {}).get(i) or shots[i][1] - TRIM
        x, y, w, h = (wins or {}).get(i) or (int(round(cxs[i] - cw / 2)), 0, cw, src_h)
        dl = "".join(f"delogo=x={fx}:y={fy}:w={fw}:h={fh}," for fx, fy, fw, fh in (fills or {}).get(i) or [])
        parts.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS,{dl}"
                     f"crop={w}:{h}:{x}:{y},scale={W}:{H}:flags=lanczos,fps={FPS},setsar=1[v{k}]")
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
    """場面長（カメラのフラッシュは切れ目にしない＝score_v2_check.segments と同じ）"""
    import score_v2_check
    return score_v2_check.segments(path)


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
    ref, ref_src = ref_face(game, work)
    rec["self_ref"] = ref_src if ref is not None else None
    if ref is None:
        rec["self_ref_why"] = ref_src
    # #36d: まず NBA 公式 TikTok / YouTube Shorts の単発（見本 1322_tt_v1）。だめなら公式の本人ハイライト → 写真版
    if ALT and DETECT:
        try:
            r = score_alt.make_alt(sys.modules[__name__], aid, game, work, ref)
            rec.update(r)
            log(f"  alt ✓ {r['source']['url']} {r['checks']['seconds']}s")
            return rec
        except NoClip as e:
            rec["alt"] = getattr(e, "alt", None)
            rec["alt_why"] = str(e)[:300]
            log(f"  alt なし: {e}")
    cands, allv = search_official(game)
    rec["search"] = allv
    if not cands:
        err = NoClip("公式の本人単独ハイライト（題に名前と試合日）が見つからない"
                     + (f"／単発: {rec['alt_why']}" if rec.get("alt_why") else ""))
        err.rec = rec
        raise err
    last_err = None
    rep_dir = os.environ.get("SCORE_CLIP_REP_DIR")
    for c in cands[:2]:
        try:
            src = download(c["id"], work)
            sw, sh, sfps, sdur = probe(src)
            shots = scene_cuts(src, sdur)
            flags, ocrlog, judged = [], {}, []
            cache_p = os.path.join(work, f"judge_{c['id']}_{'strict' if STRICT else 'lenient'}"
                                         f"{'_' + JUDGE_VER if DETECT else ''}.json")
            cache = json.load(open(cache_p)) if os.path.exists(cache_p) else {}
            if cache.get("shots") != shots or cache.get("ref") != bool(ref is not None):
                cache = {"shots": shots, "ref": bool(ref is not None), "judged": {}}
            for i, s in enumerate(shots):
                rep = os.path.join(rep_dir, f"{aid}_{c['id']}_s{i:02d}.png") if rep_dir else None
                if rep:
                    os.makedirs(rep_dir, exist_ok=True)
                jd = cache["judged"].get(str(i))
                if jd is None or (rep and not os.path.exists(rep)):
                    jd = judge_shot(src, s, ref, work, f"{c['id']}_{i}", rep, (sw, sh))
                    cache["judged"][str(i)] = jd
                    json.dump(cache, open(cache_p, "w"), ensure_ascii=False)
                jd["i"] = i
                finalize(jd)
                judged.append(jd)
                flags.append(not jd["ok"])
                if jd["values"].get("scorebar_ocr"):
                    ocrlog[i] = jd["values"]["scorebar_ocr"]
            if HIDE and DETECT:   # 中継スコアバーだけで落ちた場面: 枠をずらす/拡大する → ダメなら埋める（score_hide.py）
                hcache = cache.setdefault("hide", {})
                for k, jd in enumerate(judged):
                    if not hide_candidate(jd):
                        continue
                    h = hcache.get(str(jd["i"]))
                    if h is None or h.get("ver") != score_hide.VER:
                        log(f"  s{jd['i']}: 中継スコアバーを消せるか測る")
                        h = score_hide.plan(src, jd, sw, sh, TRIM, lambda im: self_cos(im, ref), SFACE_COS)
                        hcache[str(jd["i"])] = h
                        json.dump(cache, open(cache_p, "w"), ensure_ascii=False)
                    rec.setdefault("hide_tried", {}).setdefault(c["id"], {})[str(jd["i"])] = {
                        x: h.get(x) for x in ("ok", "method", "why", "window", "zoom", "upscale", "fill", "bars",
                                              "bar_evidence", "self_cos_max", "gfx_except_bar", "conds")}
                    if h.get("ok"):
                        judged[k] = apply_hide(jd, h)
                        flags[k] = not judged[k]["ok"]
            rec.setdefault("shots_judged", {})[c["id"]] = judged
            lidx, ltot = pick_shots(shots, [not jd["ok_lenient"] for jd in judged])
            rec.setdefault("lenient_pick", {})[c["id"]] = {
                "idx": lidx, "sec": round(ltot, 2),
                "note": "参考: 『判定できない』を通した場面（書き出しには使っていない）"}
            banned = {}   # 全コマ OCR でスコアバーの文字が残った場面 → 使わない
            for attempt in range(4):
                if DETECT:
                    idx, tot = pick_made([jd for jd in judged if jd["i"] not in banned])
                else:
                    idx, tot = pick_shots(shots, flags)
                log(f"  {c['channel']} 「{c['title']}」 {sw}x{sh} {sfps:.2f}fps {sdur:.1f}s 場面{len(shots)} "
                    f"使える場面{sum(1 for jd in judged if jd.get('ok') and jd['i'] not in banned)} → 採用 {idx} {tot:.2f}s"
                    f"（参考・判定できないを通すと {lidx}）")
                if not idx:
                    if DETECT:
                        nok = sum(1 for jd in judged if jd.get("ok") and jd["i"] not in banned)
                        raise NoClip(f"条件を全部満たす場面（本人照合・スコアバーなし/消せる・アングル・リング通過・決まった後で切れる・"
                                     f"2秒以上）が {nok} 個で、合計{MIN_TOTAL}〜{MAX_TOTAL}秒にならない（判定不可は満たさない扱い）"
                                     + (f"。全コマ OCR で文字が残り外した場面 {sorted(banned)}" if banned else ""))
                    raise NoClip(f"条件を全部満たす 2秒以上の場面が続く塊（合計{MIN_TOTAL}秒以上）が無い"
                                 f"（機械で判定できない条件＝アングルの種類・得点・プレーの終わり・本人照合 は満たさない扱い）")
                if sh < 1080:
                    raise NoClip(f"元動画が {sh}p（1080p 未満は使わない）")
                jmap = {jd["i"]: jd for jd in judged}
                cxs = {i: (jmap[i].get("detect") or {}).get("crop_cx") or motion_cx(src, shots[i], sw, sh) for i in idx}
                ends = {i: jmap[i].get("use_to") for i in idx} if DETECT else None
                wins = {i: jmap[i]["hide"]["window"] for i in idx if jmap[i].get("hide")}
                fills = {i: jmap[i]["hide"]["fill"] for i in idx if jmap[i].get("hide")}
                clip = os.path.join(work, f"clip_{aid}.mp4")
                build_clip(src, shots, idx, cxs, sw, sh, clip, ends, wins, fills)
                frames = nb_frames(clip)
                # 全コマ OCR: 時計・ピリオド・両チームの略称が1コマでも読めたら、そのコマの場面を外して選び直す
                allocr = score_hide.ocr_all_frames(clip, work, game.get("abbrs") or [], FPS)
                if allocr["hits"]:
                    bounds, t0 = [], 0
                    for i in idx:
                        L = round(((ends or {}).get(i) or shots[i][1] - TRIM) - (shots[i][0] + TRIM), 3)
                        bounds.append((i, round(t0 * FPS), round((t0 + L) * FPS)))
                        t0 += L
                    for fno, hh in allocr["hits"].items():
                        who = next((i for i, f0, f1 in bounds if f0 <= fno < f1), idx[-1])
                        banned.setdefault(who, []).append(f"{fno}: {'／'.join(hh)[:80]}")
                    rec.setdefault("ocr_retry", []).append({"idx": idx, "hits": {str(k): v for k, v in allocr["hits"].items()}})
                    log(f"  全コマ OCR で文字あり {len(allocr['hits'])}コマ → 外す場面 {sorted(banned)}")
                    continue
                break
            else:
                raise NoClip(f"全コマ OCR で文字が残る（4回選び直し）: {sorted(banned)}")
            rec["ocr_banned"] = {str(k): v[:10] for k, v in banned.items()}
            seg = clip_segments(clip)
            fz = freeze_count(clip)
            same, dmin = min_frame_diff(clip)
            txt = burned_text(clip, work, frames / FPS)
            checks = {
                "frames": frames, "seconds": round(frames / FPS, 3),
                "segments_sec": seg, "R6_all_ge_2s": all(x >= MIN_SHOT for x in seg),
                "R5a_freezedetect": fz, "R5b_same_frames": same, "R5b_min_diff": round(dmin, 3),
                "R9d_scorebar_ocr_all_frames": {"frames": allocr["frames"], "hit_frames": len(allocr["hits"])},
                "burned_text_ocr": txt,
            }
            ok = checks["R6_all_ge_2s"] and fz == 0 and same == 0 and not txt and not allocr["hits"]
            rec.update({
                "ok": ok, "clip": os.path.abspath(clip),
                "source": {"url": f"https://www.youtube.com/watch?v={c['id']}", "channel": c["channel"],
                           "title": c["title"], "size": f"{sw}x{sh}", "fps": round(sfps, 3)},
                "shots_used": [{"i": i, "src_from": round(shots[i][0] + TRIM, 3),
                                "src_to": round((ends or {}).get(i) or shots[i][1] - TRIM, 3),
                                "crop_cx": round(cxs[i]),
                                "scorebar": (jmap[i].get("hide") or {}).get("method") or "なし",
                                "window": (jmap[i].get("hide") or {}).get("window"),
                                "zoom": (jmap[i].get("hide") or {}).get("zoom", 1.0),
                                "fill": (jmap[i].get("hide") or {}).get("fill") or [],
                                "ring_pass": (jmap[i].get("detect") or {}).get("pass_in_crop")} for i in idx],
                "detect": {"on": DETECT, "model": "score_detect.py（OWLv2＋open_clip ViT-L-14）"} ,
                "shots_all": shots, "scorebar_ocr": ocrlog, "speed": "等速（setpts の速度変更なし）",
                "checks": checks,
                "unverified": ([
                    "R1 アングル: 判定モデル（CLIP ゼロショット・閾値は見本＋前回不合格の場面で決めた）の判定。目視ではない",
                    "R2/R3/R7: 判定モデル（OWLv2 のボールとリングの位置）で通過を見つけ、通過の END_AFTER 秒後で切った。"
                    "シュートの外れ（リングに当たって真下に落ちる）を通過と取り違える可能性は残る",
                    "R4 元動画に入っているスローが決まる所だけか: 判定していない（自分ではスローを足さない）",
                    "R8 主役が本人か: 顔照合（SFace）。得点した選手そのものの照合ではない（同じ場面に本人の顔が映る）",
                    "R9-d 中継スコアバーを消した場面（scorebar=shift/zoom/fill）: 消えたかは全コマ OCR（時計・ピリオド・略称）で確認。"
                    "埋めた所（fill）の見た目の自然さは判定していない",
                ] if DETECT else [
                    "R1 アングルの種類（下から/床/ゴール下/ファントム）: スコアバーの無いリプレイ場面を使っただけで種類は判定していない",
                    "R2/R3 プレーが終わってから切れているか: 元動画の場面の切れ目の手前で止めた（近似）",
                    "R4 元動画に入っているスローが決まる所だけか: 判定していない（自分ではスローを足さない）",
                    "R7 本人の得点でボールがリングを通る瞬間が見えるか: 判定していない",
                    "R8 主役が本人か: 公式の本人単独ハイライトだけを使う（題で判定）。場面ごとの背番号は見ていない",
                    "縦切り出しの横位置: 動きの重心（人物の追従ではない）",
                ]),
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


# ---------------- 5. Actions への渡し方（#36d・2026-12-07） ----------------
# clip と記録は GitHub Release「score-clips」に <id>.mp4・<id>.json として置く（git には commit しない＝push で
# 他の workflow を起こさない。video_build.py の video_status.json と同じ考え方）。
# Actions 側は video_input.route_clip が Release から <id>.json → <id>.mp4 を取る。
# 置いた後、その記事の動画がまだ作られていなければ video-build.yml を ids 指定で起動する（作成済みの記事は
# video_build.py が飛ばすので二重投稿にならない）。
REL_TAG = "score-clips"


def gh(*args, check=False):
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=check, cwd=ROOT)


def release_assets():
    r = gh("release", "view", REL_TAG, "--json", "assets", "-q", ".assets[].name")
    if r.returncode != 0:
        return None
    return set(r.stdout.split())


def publish(aid, rec, path):
    if release_assets() is None:
        gh("release", "create", REL_TAG, "--title", "610 JOURNAL 得点リールの試合映像（score_clip.py）",
           "--notes", "Mac の journal_auto/score_clip.py が置く背景 clip と記録。video_input.route_clip が読む。", check=True)
    if rec.get("ok") and rec.get("clip") and os.path.exists(rec["clip"]):
        up = os.path.join(tempfile.mkdtemp(), f"{aid}.mp4")
        shutil.copyfile(rec["clip"], up)
        gh("release", "upload", REL_TAG, up, "--clobber", check=True)
        rec["clip_release"] = {"tag": REL_TAG, "asset": f"{aid}.mp4"}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=2)
            f.write("\n")
    gh("release", "upload", REL_TAG, path, "--clobber", check=True)
    log(f"[{aid}] Release {REL_TAG} に置いた（ok={rec.get('ok')}）")


def pending_ids(hours):
    """得点型で、作られて hours 時間以内・まだ Release に記録が無い記事"""
    have = release_assets() or set()
    now = dt.datetime.now(dt.timezone.utc)
    ids = []
    for it in json.load(open(QUEUE, encoding="utf-8"))["items"]:
        if (it.get("video") or {}).get("template") != "score" or it.get("state") == "skipped":
            continue
        try:
            made = dt.datetime.fromisoformat(it["created"])
        except (KeyError, ValueError):
            continue
        if (now - made).total_seconds() <= hours * 3600 and f"{it['id']}.json" not in have:
            ids.append(it["id"])
    return ids


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--work")
    ap.add_argument("--out-dir", default=OUT_DIR)
    ap.add_argument("--pending", type=float, default=0,
                    help="ids の代わりに、作られてこの時間以内でまだ Release に記録の無い得点記事を全部")
    ap.add_argument("--publish", action="store_true",
                    help="Release「score-clips」に置き、video-build.yml を ids 指定で起動する（本番用）")
    a = ap.parse_args()
    os.makedirs(a.out_dir, exist_ok=True)
    ids = [str(i).zfill(3) for i in a.ids] + (pending_ids(a.pending) if a.pending else [])
    done = []
    for aid in ids:
        path = os.path.join(a.out_dir, f"{aid}.json")
        try:
            rec = make(aid, os.path.join(a.work, aid) if a.work else None)
        except NoClip as e:
            rec = dict(getattr(e, "rec", None) or {"id": aid})
            rec.update({"ok": False, "why": str(e)[:500]})
            log(f"[{aid}] clip なし → 写真版: {e}")
        except Exception as e:  # noqa: BLE001  1本の失敗で他の記事を止めない
            rec = {"id": aid, "ok": False, "why": f"score_clip の失敗: {type(e).__name__}: {e}"[:500]}
            log(f"[{aid}] 失敗 → 写真版: {e}")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=2)
            f.write("\n")
        log(f"[{aid}] → {path} ok={rec.get('ok')}")
        if a.publish:
            publish(aid, rec, path)
            done.append(aid)
    if a.publish and done:
        r = gh("workflow", "run", "video-build.yml", "-f", f"ids={' '.join(done)}")
        log(f"video-build.yml を起動 ids={' '.join(done)} → {'ok' if r.returncode == 0 else r.stderr.strip()[-200:]}")


if __name__ == "__main__":
    main()
