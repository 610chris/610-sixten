"""得点型（score）の写真版で使ってよい写真の条件（工程37b・2026-12-07）。

クリスの最初の不満「スコア表示の時に、選手の画像がやっぱ古かったりとか関係なかったりとかする。
できればその試合の画像とかが出回るから、そういうのから作ってほしい」への対応。
写真版の写真は「その試合（無理なら直近の試合）で、本人が自分のチームのユニフォームでプレーしている写真」に限る。

機械で判定していること（どれか1つでも引っかかったら使わない＝次の候補へ。全部だめなら NoPhoto）
  1. 投稿日: その試合の日（米国日付）〜翌々日。無ければ直近の1つ前の試合の日〜その試合の前日（＝直近の試合）。
     試合の日は ESPN のチーム日程（記事の日付以前で終わった最後の試合）で決める。日付の分からない写真は使わない。
  2. 出どころ: 写真を投稿したアカウント＝本人の今のチーム（ESPN の所属）の公式IG（TEAM_IG）。
     リーグ（@nba・各国NBA）・メディア・他チームの投稿は使わない（索引の team は「写っている選手のチーム」なので、
     投稿アカウントは credit で見る）。
     ESPN 記事の写真は、説明（caption/alt/name）に本人の姓があるものだけ。
  3. 種類: 索引の event が「チーム投稿」以外（メディアデー・練習・トレーニングキャンプ・撮影・ESPN記事＝日付が記事の日付）は使わない。
     投稿文が私服・会場入り・練習・告知・グラフィック系の言葉（下の OFFCOURT）なら使わない。
  4. 写真そのもの: 白地（ほぼ純白 ≥250 の画素で、写真の外周につながっている部分）が 4% を超える
     ／真っ平らなマス（16px 角で色のばらつきがほぼ無い）が 20% を超える → グラフィック・切り抜き・コラージュとみなして使わない。
  5. 文字: 主役の体の範囲（顔の下・左右）の文字（OCR）に、本人のチーム以外の NBA チーム名・愛称・街の呼び名
     （RIP CITY 等）があれば使わない。試合の写真には相手のユニフォームや会場の文字が写るので、体の外の文字は見ない。
  6. ユニフォーム: 主役の顔の左右下（肩の位置）に肌が出ているか（ユニフォームは袖なし）。
     肩が両方とも布で覆われている（Tシャツ・パーカー・シューティングシャツ・スーツ）なら使わない。
  7. コート上の試合中か（2026-12-09 追加）: open_clip ViT-L-14（score_detect と同じモデル）で、写真全体を
     「試合中のコート上でユニフォーム姿」の文（ONCOURT_POS）と、私服で会場入り・スーツケースで移動・練習着・
     シューティングシャツでの練習/ウォームアップ・会見・ロッカー・ベンチ・撮影スタジオ・グラフィック（ONCOURT_NEG）
     の文に当て、POS 側の確率の合計が ONCOURT_MIN 未満なら使わない。モデルが入っていない環境では判定できないので使わない。
     きっかけ: 1321 テイタムで私服・スーツケースでホテルを出る写真（celtics 投稿 "Clocking in"）が通った。
     本番の写真索引は投稿文（caption）が入っていない写真が多く（18619件中 2464件だけ）3. の投稿文の判定が効かず、
     6. の肩も片側 12.8%（背景の色）で通っていた。

  8. 焼き込みグラフィック（2026-12-09 追加）: 同じモデルで写真全体を「スコアの数字の箱のグラフィック」「チームロゴの透かし」
     の文（GRAPHIC_POS）と、ふつうの写真・選手・観客・ユニフォームの文字（GRAPHIC_NEG）に当て、POS 側の合計が
     GRAPHIC_MAX 以上なら使わない。きっかけ: 1295 ハイランドで緑枠の黒い箱「+1 79」と右上のウルブズの丸いバッジが
     焼き込まれた投稿画像が通り、日付が箱に重なった（out/check_visual_1295_photo_v4.md）。

  7・8 の点数は本番（GitHub Actions・torch が無い）では計算しない。Mac 側の journal_auto/photo_score.py が
  写真索引（photolib_index.json）の各写真に "ps"、ESPN の写真にトップレベル "espn_scores"[url] として前もって書き、
  本番はそれを読むだけ（image_ng の ps）。点数が無い・版（SCORE_VER）が違う写真は「判定不可＝使わない」。

判定しきれないこと（記録だけ）: 写真が本当に「その試合の中」で撮られたか（会場入り・試合後の写真と区別し切れない）、
小さな透かし・ロゴ（文字でないマーク）、ユニフォームの色がチームの色か。
"""
import io, json, re, urllib.parse, urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
from PIL import Image, ImageOps

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
US_TZ = ZoneInfo("America/New_York")
AFTER_DAYS = 2                 # 試合の日〜翌々日
OK_EVENTS = {"チーム投稿"}  # ライブラリの「ESPN記事」は日付が記事の日付で、写真の撮影日ではない（362 の移籍前写真）ので使わない
OFFCOURT = re.compile(
    r"clock(ing|ed)?[ -]?in|\bfits?\b|rocked|\bdrip\b|arriv|pre-?game|shoot-?around|practice|media ?day|photo ?shoot|"
    r"portrait|work-?out|weekend work|warm-?ups?|wheels up|flight|travel|locker|\bsuit(ed)?\b|ready for|game ?day|"
    r"community|visit|holiday|birthday|christmas|thanksgiving|charity|school|hospital|signing|contract|award|"
    r"of the (week|month)|til tip|until tip|tip-?off|starting (five|5)|lineup|vote|ballot|📍|🎂|tickets?\b|giveaway|merch|jersey drop|new threads|uniform reveal",
    re.I)
WHITE_V = 250
WHITE_MAX = 0.04
FLAT_STD = 1.5
FLAT_MAX = 0.20
SHOULDER_SKIN_MIN = 0.12       # 肩の窓のうち肌色の割合がこれ未満なら「布で覆われている」
# 7. コート上の試合中か（CLIP）。値は 1301〜1322・1295 の候補写真 99枚で決めた（out/maker_photofilter.md）:
#    私服・移動・練習・ウォームアップ・会見・ロッカー・ベンチ・撮影は最大 0.717（スタジオ撮影）、
#    試合中のコート上の写真は 0.80 以上（クリスOK済みの 1304/1317/1321 v8 の写真は 0.98/0.914/0.998）
ONCOURT_MIN = 0.75
ONCOURT_POS = [
    "a basketball player in his team jersey playing in an NBA game on the court",
    "a basketball player in uniform shooting, dribbling or dunking during a game in a crowded arena",
    "a basketball player in a sleeveless game jersey reacting on the court during an NBA game"]
ONCOURT_NEG = [
    "a man in casual street clothes walking into the arena before the game",
    "a man walking with a suitcase outside a hotel",
    "a basketball player in a t-shirt or hoodie at practice in an empty gym",
    "a basketball player warming up in a shooting shirt in an empty arena",
    "a man speaking at a press conference podium with microphones",
    "basketball players in the locker room",
    "a basketball player sitting on the bench wearing a warm-up jacket",
    "a posed studio portrait of a man in fashion clothes",
    "a sports graphic poster with large text and numbers",
    "a basketball player wearing a t-shirt dunking at a team practice facility"]
# 8. 焼き込みグラフィック（CLIP・写真全体）。値は同じ 99枚＋1295 で決めた（out/maker_indexscore2.md）:
#    クリスOK済みの 1304/1317/1321 v8 の写真は 0.000/0.005/0.008、1295 の DgiwgUYGAzW-2（「+1 79」の箱・ロゴバッジ）は 0.997。
#    99枚で 0.3 以上は 27枚（うち 21枚は 7. 以前で既に不採用・残り 6枚は索引 OCR でも焼き込み文字/スコア表示の入った投稿画像）
GRAPHIC_MAX = 0.3
GRAPHIC_POS = ["a digital graphic overlay with a score number in a box",
               "a team logo watermark"]
GRAPHIC_NEG = ["a sports photograph", "a basketball player", "an arena crowd", "a jersey with letters and a number"]
# 点数の版。上の文・モデルを変えたら必ず上げる（索引の古い点数は「判定不可」になり、Mac 側が付け直す）
SCORE_MODEL = "open_clip ViT-L-14 laion2b_s32b_b82k"
SCORE_VER = "oc1-gr1-20261209"
_oc = {}

TEAM_IG = {
    "ATL": "atlhawks", "BOS": "celtics", "BKN": "brooklynnets", "CHA": "hornets", "CHI": "chicagobulls", "CLE": "cavs",
    "DAL": "dallasmavs", "DEN": "nuggets", "DET": "detroitpistons", "GSW": "warriors", "HOU": "houstonrockets",
    "IND": "pacers", "LAC": "laclippers", "LAL": "lakers", "MEM": "memgrizz", "MIA": "miamiheat", "MIL": "bucks",
    "MIN": "timberwolves", "NOP": "pelicansnba", "NYK": "nyknicks", "OKC": "okcthunder", "ORL": "orlandomagic",
    "PHI": "sixers", "PHX": "suns", "POR": "trailblazers", "SAC": "sacramentokings", "SAS": "spurs", "TOR": "raptors",
    "UTA": "utahjazz", "WAS": "washwizards",
}
ESPN_TO_LIB = {"SA": "SAS", "GS": "GSW", "NY": "NYK", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS"}
# 文字に出たら「そのチームのもの」とみなす言葉（チーム名・愛称・街の呼び名）
TEAM_WORDS = {
    "ATL": ["hawks", "atlanta"], "BOS": ["celtics", "boston"], "BKN": ["nets", "brooklyn"],
    "CHA": ["hornets", "charlotte", "buzz city"], "CHI": ["bulls", "chicago"], "CLE": ["cavaliers", "cavs", "cleveland"],
    "DAL": ["mavericks", "mavs", "dallas"], "DEN": ["nuggets", "denver", "mile high"], "DET": ["pistons", "detroit", "motor city"],
    "GSW": ["warriors", "golden state", "the town", "dub nation"], "HOU": ["rockets", "houston", "clutch city"],
    "IND": ["pacers", "indiana"], "LAC": ["clippers"], "LAL": ["lakers"], "MEM": ["grizzlies", "memphis", "grit grind"],
    "MIA": ["heat", "miami", "heat culture"], "MIL": ["bucks", "milwaukee"], "MIN": ["timberwolves", "wolves", "minnesota"],
    "NOP": ["pelicans", "new orleans"], "NYK": ["knicks", "new york"], "OKC": ["thunder", "oklahoma"],
    "ORL": ["magic", "orlando"], "PHI": ["76ers", "sixers", "philadelphia", "phila"], "PHX": ["suns", "phoenix"],
    "POR": ["trail blazers", "blazers", "portland", "rip city", "ripcity"], "SAC": ["kings", "sacramento"],
    "SAS": ["spurs", "san antonio"], "TOR": ["raptors", "toronto"], "UTA": ["jazz", "utah"], "WAS": ["wizards", "washington"],
}


def _get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def lib_team(abbr):
    return ESPN_TO_LIB.get(abbr, abbr)


# ── 1. 試合の日 ──
def player_team(name):
    """選手名 → (ESPN 選手ID, ESPN チーム略号, チーム名)。取れなければ (None, None, None)"""
    d = json.loads(_get("https://site.web.api.espn.com/apis/common/v3/search?query="
                        + urllib.parse.quote(name) + "&type=player&limit=5"))
    pid = next((it["id"] for it in d.get("items") or []
                if it.get("league") == "nba" and _norm(it.get("displayName")) == _norm(name)), None)
    if not pid:
        return None, None, None
    a = json.loads(_get(f"https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/athletes/{pid}"))
    t = (a.get("athlete") or {}).get("team") or {}
    return pid, t.get("abbreviation"), t.get("displayName")


def games_before(espn_abbr, art_date):
    """チームの日程から、記事の日付以前に終わった試合を新しい順に [(米国日付, 相手の略号, 試合ID)]"""
    d = json.loads(_get(f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{espn_abbr}/schedule"))
    out = []
    for ev in d.get("events") or []:
        comp = (ev.get("competitions") or [{}])[0]
        if not ((comp.get("status") or {}).get("type") or {}).get("completed"):
            continue
        us = datetime.fromisoformat(ev["date"].replace("Z", "+00:00")).astimezone(US_TZ).date()
        if us > art_date:
            continue
        opp = next((c["team"]["abbreviation"] for c in comp.get("competitors") or []
                    if c["team"]["abbreviation"] != espn_abbr), "")
        out.append((us, opp, ev.get("id")))
    return sorted(out, reverse=True)


def windows(name, art_date):
    """→ dict(team=ライブラリの略号, team_name, pid, windows=[(段, 始め, 終わり, 説明)])。取れなければ None"""
    pid, abbr, tname = player_team(name)
    if not abbr:
        return None
    gs = games_before(abbr, art_date)
    if not gs:
        return None
    g0 = gs[0]
    ws = [(0, g0[0], g0[0] + timedelta(days=AFTER_DAYS), f"その試合 {g0[0]} vs {lib_team(g0[1])}")]
    if len(gs) > 1:
        g1 = gs[1]
        ws.append((1, g1[0], g0[0] - timedelta(days=1), f"直近の試合 {g1[0]} vs {lib_team(g1[1])}"))
    return {"team": lib_team(abbr), "team_name": tname, "pid": pid, "windows": ws,
            "game": g0[0], "opp": lib_team(g0[1]), "event": g0[2]}


def game_summary_images(event_id):
    """ESPN の試合ページ（summary）に載っている記事の写真 [{url, name, alt, caption, credit}]。
    試合の記事の写真は、その試合（またはその週）の写真で、name/alt に写っている選手名が入っている"""
    d = json.loads(_get(f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={event_id}"))
    out, seen = [], set()

    def walk(o):
        if isinstance(o, dict):
            if "/photo/" in str(o.get("url", "")) and o["url"] not in seen:
                seen.add(o["url"])
                out.append(o)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk({k: d.get(k) for k in ("news", "article", "header")})
    return out


def tier_of(day, info):
    """投稿日 → 段（0=その試合・1=直近の試合）か None"""
    if not day:
        return None
    for t, a, b, _ in info["windows"]:
        if a <= day <= b:
            return t
    return None


# ── 3. 種類（索引・投稿文） ──
def meta_ng(e, info):
    """ライブラリ索引の1件 → 使えない理由 or None"""
    if e.get("event") not in OK_EVENTS:
        return f"種類「{e.get('event')}」"
    acct = re.sub(r"\s*\(Instagram\)\s*$", "", (e.get("credit") or "").split("/")[-1]).strip().lstrip("@").lower()
    if acct != TEAM_IG.get(info["team"]):
        return f"投稿元 {acct or '不明'} ≠ 本人のチームの公式 {TEAM_IG.get(info['team'])}"
    m = OFFCOURT.search(e.get("caption") or "")
    if m:
        return f"投稿文が試合外（「{m.group(0)}」）"
    return None


# ── 4〜6. 写真そのもの ──
def white_flat(im):
    """→ (外周につながった白地の割合, 真っ平らなマスの割合)"""
    import cv2
    a = np.asarray(im.convert("RGB").resize((360, round(360 * im.height / im.width))), dtype=np.int16)
    white = (a.min(axis=2) >= WHITE_V).astype(np.uint8)
    n, lab = cv2.connectedComponents(white, connectivity=4)
    edge = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
    wfrac = float(np.isin(lab, list(edge)).mean()) if edge else 0.0
    h, w = a.shape[:2]
    B = 8  # 360px 幅で 8px ≒ 元の 16px 前後
    flat = tot = 0
    for y in range(0, h - B + 1, B):
        for x in range(0, w - B + 1, B):
            blk = a[y:y + B, x:x + B]
            tot += 1
            if blk.reshape(-1, 3).std(axis=0).max() < FLAT_STD:
                flat += 1
    return wfrac, flat / max(tot, 1)


def other_team_word(ocr_items, team):
    """OCR の [[x, y, w, h, 文字], ...] → 本人のチーム以外のチームの言葉 (チーム, 文字) or None"""
    text = " " + " ".join(str(it[4]) for it in ocr_items or []).lower() + " "
    flat = _norm(text)
    for t, words in TEAM_WORDS.items():
        if t == team:
            continue
        for w in words:
            hit = re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", text) if " " in w or len(w) <= 5 \
                else (w.replace(" ", "") in flat)
            if hit:
                # 本人のチームの言葉の一部（例 "heat" in "heat culture" ではなく、"kings" in "brooklyn kings" 等）は気にしない
                return t, w
    return None


def shoulder_skin(im, face):
    """face: 写真比の (cx, cy, w, h) の主役の顔 → (左肩の肌率, 右肩の肌率)。
    顔の中央の肌色（YCrCb）に近い画素を数える。肩の窓は あごの下 0.4〜1.4 顔高・顔の中心から横へ 0.9〜2.0 顔幅"""
    import cv2
    rgb = np.asarray(im.convert("RGB"))
    H, W = rgb.shape[:2]
    cx, cy, fw, fh = face[0] * W, face[1] * H, face[2] * W, face[3] * H
    ycc = cv2.cvtColor(rgb, cv2.COLOR_RGB2YCrCb).astype(np.int16)
    fx0, fx1 = int(cx - fw * 0.2), int(cx + fw * 0.2)
    fy0, fy1 = int(cy - fh * 0.05), int(cy + fh * 0.25)
    patch = ycc[max(fy0, 0):max(fy1, 1), max(fx0, 0):max(fx1, 1)].reshape(-1, 3)
    if len(patch) < 20:
        return None
    ref = np.median(patch, axis=0)
    chin = cy + fh * 0.5
    res = []
    for side in (-1, 1):
        xa, xb = sorted((cx + side * fw * 0.9, cx + side * fw * 2.0))
        ya, yb = chin + fh * 0.4, chin + fh * 1.4
        xa, xb = int(max(xa, 0)), int(min(xb, W))
        ya, yb = int(max(ya, 0)), int(min(yb, H))
        if xb - xa < 4 or yb - ya < 4:
            res.append(None)
            continue
        win = ycc[ya:yb, xa:xb].reshape(-1, 3)
        d = np.abs(win[:, 1:] - ref[1:]).max(axis=1)
        lum_ok = np.abs(win[:, 0] - ref[0]) < 70
        res.append(float(((d < 12) & lum_ok).mean()))
    return tuple(res)


def main_face(im, names_check=None):
    """一番大きい顔（写真比 cx, cy, w, h）。取れなければ None"""
    import score_photo_face as spf
    fs = spf.detect_faces(im)
    if not fs:
        return None
    f = max(fs, key=lambda b: b[2] * b[3])
    W, H = im.size
    return ((f[0] + f[2] / 2) / W, (f[1] + f[3] / 2) / H, f[2] / W, f[3] / H)


def body_ocr(ocr_items, face):
    """OCR のうち主役の体の範囲（あごの下〜顔高6つ分・顔の中心から左右へ顔幅1.8つ分）にある文字だけ"""
    cx, cy, fw, fh = face
    x0, x1, y0, y1 = cx - fw * 1.8, cx + fw * 1.8, cy + fh * 0.4, cy + fh * 6.5
    out = []
    for it in ocr_items or []:
        x, y, w, h = it[:4]
        mx, my = x + w / 2, y + h / 2
        if x0 <= mx <= x1 and y0 <= my <= y1:
            out.append(it)
    return out


def _img_feat(im):
    import score_detect as sd
    import torch
    model, pre, _ = sd._clip()
    with torch.no_grad():
        f = model.encode_image(pre(im.convert("RGB")).unsqueeze(0).to(sd._dev()))
        return f / f.norm(dim=-1, keepdim=True)


def _clip_probs(f, key, texts):
    import score_detect as sd
    import torch, open_clip
    model, _, _ = sd._clip()
    if key not in _oc:
        tok = open_clip.get_tokenizer(sd.CLIP_ARCH)
        with torch.no_grad():
            tf = model.encode_text(tok(texts).to(sd._dev()))
            _oc[key] = tf / tf.norm(dim=-1, keepdim=True)
    with torch.no_grad():
        return (100 * f @ _oc[key].T).softmax(-1)[0].float().cpu().tolist()


def clip_scores(im):
    """Mac 側（photo_score.py）だけが呼ぶ。索引に書く点数 {"v", "oc", "oc_top", "gr"}。モデルが無ければ None
    oc = 7. コート上の試合中か（ONCOURT_POS の確率の合計）・oc_top = 一番近い文・gr = 8. 焼き込みグラフィック（GRAPHIC_POS の合計）"""
    import score_detect as sd
    if not sd.available():
        return None
    f = _img_feat(im)
    labels = ONCOURT_POS + ONCOURT_NEG
    p = _clip_probs(f, "tf", labels)
    top = max(range(len(p)), key=lambda j: p[j])
    g = _clip_probs(f, "gr", GRAPHIC_POS + GRAPHIC_NEG)
    return {"v": SCORE_VER, "oc": round(sum(p[:len(ONCOURT_POS)]), 4), "oc_top": labels[top][:60],
            "gr": round(sum(g[:len(GRAPHIC_POS)]), 4)}


def image_ng(im, info, ocr_items=None, ps=None):
    """写真そのものの判定 → (使えない理由 or None, 数値の記録)。ocr_items=None は OCR なし（判定しきれないとして記録）。
    ps: Mac 側で前もって付けた点数（索引の "ps" / "espn_scores"[url]）。無い・版違いなら判定不可＝使わない"""
    rec = {}
    wf, ff = white_flat(im)
    rec["white"], rec["flat"] = round(wf, 3), round(ff, 3)
    if wf > WHITE_MAX:
        return f"白地 {wf:.0%}（グラフィック・切り抜きの恐れ）", rec
    if ff > FLAT_MAX:
        return f"平らな面 {ff:.0%}（グラフィック・コラージュの恐れ）", rec
    face = main_face(im)
    if not face:
        return "顔が取れない", rec
    if ocr_items is None:
        rec["ocr"] = "なし（判定しきれない）"
    else:
        body = body_ocr(ocr_items, face)
        rec["body_words"] = [str(it[4]) for it in body][:12]
        hit = other_team_word(body, info["team"])
        if hit:
            return f"体の文字に他チーム {hit[0]}「{hit[1]}」", rec
    sk = shoulder_skin(im, face)
    rec["shoulder_skin"] = [None if v is None else round(v, 3) for v in sk] if sk else None
    if sk and all(v is not None for v in sk) and max(sk) < SHOULDER_SKIN_MIN:
        return f"肩が両方とも布（肌 {sk[0]:.0%}/{sk[1]:.0%}）＝ユニフォーム姿でない恐れ", rec
    if not ps or ps.get("v") != SCORE_VER:
        rec["ps"] = ps.get("v") if ps else None
        return (f"コート上・グラフィックの判定点数が無い（Mac 側で未判定 or 版 {ps.get('v') if ps else '-'} ≠ {SCORE_VER}）"), rec
    rec["oncourt"], rec["oncourt_top"], rec["graphic"] = ps["oc"], (ps.get("oc_top") or "")[:60], ps["gr"]
    if ps["oc"] < ONCOURT_MIN:
        return f"コート上の試合中でない恐れ（{ps['oc']:.2f} < {ONCOURT_MIN}・近い文「{(ps.get('oc_top') or '')[:50]}」）", rec
    if ps["gr"] >= GRAPHIC_MAX:
        return f"焼き込みグラフィック（スコアの箱・ロゴの透かし等）の恐れ（{ps['gr']:.2f} ≥ {GRAPHIC_MAX}）", rec
    return None, rec


def load(data):
    return ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
