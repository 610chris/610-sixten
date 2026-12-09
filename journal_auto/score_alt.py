#!/usr/bin/env python3
"""score_alt.py — 得点の型 V2 の背景を NBA 公式 TikTok / YouTube Shorts の単発クリップから作る（#36d・2026-12-07）

見本: 1322 モラント out/alt/1322_tt_v1.mp4（NBA 公式 TikTok・題字は切り出し枠で外す・決まる所を 0.5倍で 7.5秒）。
score_clip.make() が公式の本人ハイライト（YouTube 長尺）より先に呼ぶ。作れなければ NoClip → 今までの流れ → 写真版。

流れ:
  1. 探す: TikTok @nba と YouTube @NBA/shorts の新着一覧（yt-dlp・ログインなし）から、題に本人の名前（姓・愛称）が
     あるものだけ。
  2. その試合か（R9）: 投稿時刻が「その試合の開始 〜 そのチームの次の試合の開始」の間にあること（ESPN の日程）。
     題に両チーム以外の NBA チーム名があるもの・全試合ハイライト・アシスト/ブロックが主役の題は使わない。
  3. 取得 → 焼き込みの題字・箱（白い箱／動かない文字）の位置を測り、その上（と下）を避ける縦の枠で切り出す。
     塗りつぶし（delogo）はしない。枠が小さくなりすぎる（拡大 MAX_UPSCALE 倍超）・リングが枠に入らない → 使わない。
     決まる瞬間のリングが得点の数字（NUM_ZONE）の下に NUM_COVER_MAX 以上かくれる → 枠を横にずらす。ずらせない → 使わない。
  4. 判定モデル（score_detect）で 枠の中のリング通過（R7）・アングル（R1: 場面全体と決まる瞬間・通過時のリングの大きさ）。
     本人照合（顔）は測って記録するが、題に名前のある単発なので合否には使わない（R8 は題で判断）。
  5. 長さ: 通過を含む1場面だけを使う。決まった END_AFTER 秒後で切る（R2）。7秒未満なら決まる所（ネットを抜ける所の
     SLOW_MAX 秒前まで）だけ 0.5倍にして延ばす（R4・元が 50fps 以上の時だけ＝同じコマを繰り返さない R5）。
     それでも 7秒に届かない → 使わない。
  6. 書き出した clip を score_clip と同じ機械チェック（止め絵・隣コマ差・場面長・焼き込み文字 OCR・全コマのスコアバー OCR）。
"""
import datetime as dt, json, os, re, unicodedata

import score_detect as D

TIKTOK_LIST = "https://www.tiktok.com/@nba"
SHORTS_LIST = "https://www.youtube.com/@NBA/shorts"
LIST_N = int(os.environ.get("SCORE_ALT_LIST_N", "200"))     # 新着をここまで見る（150件で約3日分・2026-12-07 調べ）
MAX_DUR = 60.0           # 単発クリップの長さの上限（秒）。全試合ハイライト（80〜90秒）を除く
MAX_UPSCALE = 1.60       # 題字を避けて切り出した枠を 1920 に拡大する倍率の上限（1322 は 1.35）
SLOW = 0.5               # 1322 と同じ
SLOW_MAX = 3.10          # 0.5倍にするのは ネットを抜ける所の 3.1秒前まで（1322: 踏み切り n60〜ネット n245 = 3.1秒）
# 得点の数字（ScoreVideoV2 の「32 PTS」・文字の位置は変えない）が出力 1080x1920 で占める所（x0, y0, x1, y1）。
# 1295_auto_v2 のコマで実測（「32」x270〜645・y765〜1020／「PTS」〜x810）に余白を足した。2桁まで。
NUM_ZONE = (250, 740, 830, 1040)
NUM_COVER_MAX = 0.5   # 決まる瞬間のリングの箱がこの割合以上 数字の所に入る枠は使わない（R7「通る瞬間が画面に見える」。
                      # 1295 Shorts: リング中心に寄せた枠でリングが数字の真下＝1.0・check_visual_1295_auto ❌／1322 tt 0.138）
SLOW_MIN_FPS = 50.0      # 0.5倍で元のコマを1枚ずつ使えるのは 50fps 以上（30fps 出力）
TARGET = 7.5             # 延ばす時の目標の長さ（1322 と同じ）
ISO_GAP = 5              # スコアバーの OCR で「1コマだけの読み」とみなす間隔（コマ）
CANDS = 6                # 取得して試す候補の数（投稿が試合に近い順）
TEAMS = ["Hawks", "Celtics", "Nets", "Hornets", "Bulls", "Cavaliers", "Cavs", "Mavericks", "Mavs", "Nuggets",
         "Pistons", "Warriors", "Rockets", "Pacers", "Clippers", "Lakers", "Grizzlies", "Heat", "Bucks",
         "Timberwolves", "Wolves", "Pelicans", "Knicks", "Thunder", "OKC", "Magic", "76ers", "Sixers", "Suns",
         "Trail Blazers", "Blazers", "Kings", "Spurs", "Raptors", "Jazz", "Wizards"]
ALIAS = {"Mavericks": ["Mavs"], "Cavaliers": ["Cavs"], "Timberwolves": ["Wolves"], "Thunder": ["OKC"],
         "76ers": ["Sixers"], "Trail Blazers": ["Blazers"]}
NICK = {"victor wembanyama": ["wemby"], "nah'shon hyland": ["bones"], "shai gilgeous-alexander": ["sga", "shai"],
        "lebron james": ["lebron", "bron"], "stephen curry": ["steph"], "giannis antetokounmpo": ["giannis"],
        "anthony edwards": ["ant"], "luka doncic": ["luka"], "nikola jokic": ["jokic", "joker"]}
NOT_MAIN = re.compile(r"\b(assist|dime|dish|block|blocks|rejected|rejection|swat|steal|defense|full game|"
                      r"recap|throwback|this day|on this date|career|season|top \d+|every |"
                      r"postgame|interview|mic'?d up|drafted|bringing back|all love|trivia|reacts?)", re.I)


def _norm(s):
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


def names(player):
    p = _norm(player)
    return [p.split()[-1].replace("'", "")] + NICK.get(p, [])


def _has(title, words):
    t = _norm(title).replace("'", "")
    return any(re.search(r"(?<![a-z])" + re.escape(w.replace("'", "")) + r"(?![a-z])", t) for w in words)


def _ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def game_window(SC, game):
    """(開始の UNIX 秒, そのチームの次の試合の開始の UNIX 秒)。次の試合が分からない時は開始の 36時間後"""
    start = _ts(game["start"])
    nxt = start + 36 * 3600
    try:
        sch = SC.get(f"{SC.API}/teams/{game['team_id']}/schedule")
        later = sorted(_ts(e["date"]) for e in sch.get("events", []) if _ts(e["date"]) > start + 3600)
        if later:
            nxt = min(later[0], start + 72 * 3600)
    except Exception as e:  # noqa: BLE001
        SC.log(f"  alt: 次の試合の日程が取れない（{e}）→ 開始の36時間後まで")
    return start, nxt


def _list(SC, url, fmt):
    r = SC.run(["yt-dlp", "--flat-playlist", "--playlist-end", str(LIST_N), "--print", fmt, url], timeout=600)
    return [ln.split("\t") for ln in r.stdout.splitlines() if ln.count("\t") >= 2]


def search(SC, game):
    """候補（新しい順）と、見た全件（不採用の理由つき）"""
    start, nxt = game_window(SC, game)
    nm = names(game["player"])
    mine = {game.get("team_name", ""), game["team"], game.get("opponent_name", ""), game["opponent"]}
    mine |= {a for k in list(mine) for a in ALIAS.get(k, [])}
    others = [t for t in TEAMS if not any(t.lower() in m.lower() for m in mine if m)]
    seen, found = [], []
    for kind, url, fmt in (("tiktok", TIKTOK_LIST, "%(id)s\t%(timestamp)s\t%(duration)s\t%(title)s"),
                           ("shorts", SHORTS_LIST, "%(id)s\t%(timestamp)s\t%(duration)s\t%(title)s")):
        rows = _list(SC, url, fmt)
        seen.append({"list": url, "n": len(rows)})
        for row in rows:
            vid, ts, dur, title = row[0], row[1], row[2], "\t".join(row[3:])
            if not _has(title, nm):
                continue
            f = {"kind": kind, "id": vid, "title": title,
                 "url": (f"https://www.tiktok.com/@nba/video/{vid}" if kind == "tiktok"
                         else f"https://www.youtube.com/shorts/{vid}")}
            if kind == "shorts":   # 一覧では日付・長さが取れないので1本ずつ引く
                r = SC.run(["yt-dlp", "--skip-download", "--print", "%(timestamp)s\t%(duration)s", f["url"]], timeout=120)
                p = (r.stdout.strip().split("\t") + ["NA", "NA"])[:2]
                ts, dur = p
            why = []
            try:
                f["ts"] = int(float(ts))
                f["posted"] = dt.datetime.utcfromtimestamp(f["ts"]).isoformat() + "Z"
                if not (start <= f["ts"] <= nxt):
                    why.append(f"投稿時刻がその試合の開始〜次の試合の開始の外（{f['posted']}）")
            except ValueError:
                why.append("投稿時刻が取れない")
            try:
                f["duration"] = float(dur)
                if f["duration"] > MAX_DUR:
                    why.append(f"長い {dur}s（全試合ハイライト等）")
            except ValueError:
                why.append("長さ不明")
            o = [t for t in others if _has(title, [t.lower()])]
            if o:
                why.append(f"題に別のチーム名 {o}")
            if NOT_MAIN.search(title):
                why.append("題が得点以外/まとめ（アシスト・ブロック・全試合 等）")
            f["reject"] = why
            found.append(f)
    ok = [f for f in found if not f["reject"]]
    ok.sort(key=lambda f: f["ts"])   # 試合に近い（早い）投稿から
    return ok, found, {"window_utc": [dt.datetime.utcfromtimestamp(start).isoformat() + "Z",
                                      dt.datetime.utcfromtimestamp(nxt).isoformat() + "Z"], "lists": seen}


def download(SC, f, work):
    out = os.path.join(work, f"alt_{f['kind']}_{f['id']}.mp4")
    if not os.path.exists(out):
        r = SC.run(["yt-dlp", "-f", "bv*[height<=1920][ext=mp4]/bv*[ext=mp4]/b[ext=mp4]/b", "--no-playlist",
                    "-o", out, f["url"]], timeout=600)
        if r.returncode != 0 or not os.path.exists(out):
            raise SC.NoClip(f"取得失敗 {f['id']}: {r.stderr.strip()[-200:]}")
    return out


# ---------------- 焼き込みの題字・箱 ----------------
def overlay_rows(path, a, b, sw, sh, step=0.2):
    """焼き込みの題字・箱の上下の範囲。(下側の箱の上端 y, 上側の箱の下端 y)（無ければ sh, 0）。
    白い箱: 行の 35% 以上がほぼ白（最小のチャンネル > 225）。動かない文字: 0.2秒おきのコマで画素がほぼ変わらず（標準偏差 < 4）、
    かつ縦の輪郭が多い行。どちらも 画面の下 50% と上 20% だけ見る（真ん中のコートの白い線は数えない）"""
    import cv2, numpy as np
    frs = [cv2.resize(fr, (sw // 4, sh // 4)) for _, fr in D._frames(path, a, b, step)]
    if not frs:
        return sh, 0
    st = np.stack(frs).astype(np.float32)
    white = (st.min(axis=3) > 225).mean(axis=2)          # コマ×行 の白の割合
    white_rows = (white >= 0.35).mean(axis=0) >= 0.6   # 6割以上のコマで白い＝題字の箱（白いユニフォームは動く）
    gray = st.mean(axis=3)
    still = (gray.std(axis=0) < 4.0)                      # 行×列
    ex = np.abs(np.diff(gray, axis=2)).mean(axis=0) > 25  # 縦の輪郭（文字）
    ex = np.pad(ex, ((0, 0), (0, 1)))
    text_rows = (still & ex).mean(axis=1) > 0.04
    bad = white_rows | text_rows
    H4 = bad.shape[0]
    bot = [y for y in range(H4 // 2, H4) if bad[y]]
    top = [y for y in range(0, H4 // 5) if bad[y]]
    return (min(bot) * 4 if bot else sh), ((max(top) + 1) * 4 if top else 0)


def window_for(sw, sh, y_top, y_bot, hoop_cx, margin=8):
    """題字を避けた 9:16 の枠 (x, y, w, h)。作れなければ None"""
    y0 = y_top + margin if y_top else 0
    y1 = y_bot - margin if y_bot < sh else sh
    h = y1 - y0
    w = int(round(h * 9 / 16 / 2) * 2)
    if w > sw:
        w = sw - sw % 2
        h = int(round(w * 16 / 9))
    if h <= 0 or 1920 / h > MAX_UPSCALE:
        return None
    x = int(round(min(max(hoop_cx - w / 2, 0), sw - w)))
    return x, int(y0), w, int(h)


def num_cover(tr, t, win):
    """時刻 t（決まる瞬間）のリングの箱のうち、出力で得点の数字（NUM_ZONE）の所に入る割合（0〜1）。リングが無ければ None"""
    k = min(range(len(tr)), key=lambda i: abs(tr[i]["t"] - t))
    hb = D._smooth_hoop(tr, k)
    if hb is None:
        return None
    x, y, w, h = win
    X0, X1 = (hb[0] - x) * 1080 / w, (hb[2] - x) * 1080 / w
    Y0, Y1 = (hb[1] - y) * 1920 / h, (hb[3] - y) * 1920 / h
    zx0, zy0, zx1, zy1 = NUM_ZONE
    iw = max(0.0, min(X1, zx1) - max(X0, zx0))
    ih = max(0.0, min(Y1, zy1) - max(Y0, zy0))
    area = max(1e-6, (X1 - X0) * (Y1 - Y0))
    return round(iw * ih / area, 3)


# ---------------- 1本を判定して clip にする ----------------
def flash_merged_shots(SC, path, dur):
    """場面の切れ目（scene>0.12）のうち、カメラのフラッシュ（数コマだけ明るくなって元に戻る）を切れ目から外す"""
    import score_v2_check as V
    cuts = [a for a, _ in SC.scene_cuts(path, dur)][1:]
    cuts = [t for t in cuts if not V.is_flash(path, t)]
    edges = [0.0] + cuts + [dur]
    return [[round(a, 3), round(b, 3)] for a, b in zip(edges, edges[1:]) if b - a > 0.05]


def judge_one(SC, path, sw, sh, sfps, sdur, ref, work):
    shots = flash_merged_shots(SC, path, sdur)
    out = {"shots": shots}
    # 通過を含む場面を後ろから探す（最後の決まる所を使う）
    for si in range(len(shots) - 1, -1, -1):
        a, b = shots[si][0] + SC.TRIM, shots[si][1] - SC.TRIM
        if b - a < 1.0:
            continue
        tr = D.track(path, a, b)
        allp = D.ring_passes(tr)
        if not allp:
            continue
        k = min(range(len(tr)), key=lambda i: abs(tr[i]["t"] - allp[-1]))
        hp = D._smooth_hoop(tr, k)
        hoop_cx = (hp[0] + hp[2]) / 2 if hp else sw / 2
        y_bot, y_top = overlay_rows(path, a, b, sw, sh)
        win = window_for(sw, sh, y_top, y_bot, hoop_cx)
        r = {"shot": si, "a": round(a, 3), "b": round(b, 3), "overlay_bottom_y": y_bot, "overlay_top_y": y_top,
             "window": win, "passes": allp}
        out["judged"] = r
        if win is None:
            r["why"] = f"題字を避けると枠が小さすぎる（下の題字 y{y_bot}・上 y{y_top}・拡大 {MAX_UPSCALE} 倍まで）"
            return out
        x, y, w, h = win

        def hy_in(t):
            kk = min(range(len(tr)), key=lambda i: abs(tr[i]["t"] - t))
            hb = D._smooth_hoop(tr, kk)
            return hb is not None and y + 0.1 * h <= (hb[1] + hb[3]) / 2 <= y + 0.9 * h \
                and x + 0.1 * w <= (hb[0] + hb[2]) / 2 <= x + 0.9 * w
        inp = [p for p in D.ring_passes(tr, (x, w)) if hy_in(p)]
        inp_end = [p for p in D.ring_passes(tr, (x, w), last=True) if hy_in(p)]
        tp = (inp_end or inp or [None])[-1]
        cover = num_cover(tr, tp, win) if tp is not None else None
        r["num_cover"] = cover
        if cover is not None and cover >= NUM_COVER_MAX:
            # 枠を横にずらして、決まる瞬間のリングを数字の所から外す（重なりが一番小さい位置・同じなら元の枠に近い方。
            # リングは枠の 10〜90% の内側＝hy_in）
            x_from = x
            best_x, best_c = None, None
            for nx in sorted(range(0, sw - w + 1, 8), key=lambda v: abs(v - x_from)):
                x = nx
                c = num_cover(tr, tp, (nx, y, w, h))
                if hy_in(tp) and c is not None and c < NUM_COVER_MAX and (best_c is None or c < best_c):
                    best_x, best_c = nx, c
            x = best_x if best_x is not None else x_from
            win = (x, y, w, h)
            r["window"] = win
            r["window_shift"] = {"from_x": x_from, "to_x": best_x, "num_cover_before": cover,
                                 "num_cover_after": num_cover(tr, tp, win) if best_x is not None else None}
            inp = [p for p in D.ring_passes(tr, (x, w)) if hy_in(p)]
            inp_end = [p for p in D.ring_passes(tr, (x, w), last=True) if hy_in(p)]
        ep = D.end_point(inp_end or inp, a, b)
        ng, vals = D.angle_ng(path, a, ep["end_at"] or b, None, 0.5, win)
        png, pvals = D.angle_at_pass(path, inp, a, b, win=win)
        hw = D.hoop_size_at(tr, inp[-1] if inp else None, h)
        best = -1.0
        for t, fr in D._frames(path, a, ep["end_at"] or b, 0.25):
            best = max(best, SC.self_cos(fr[y:y + h, x:x + w], ref))
        ang = D.angle_verdict(ng, png, hw)
        r.update({"pass_in_window": inp, "pass_end_in_window": inp_end, **ep, "angle_ng": ng, "angle_frames": vals,
                  "angle_pass_ng": png, "angle_pass_frames": pvals, "hoop_w_pass": hw, "angle": ang,
                  "self_cos_max": round(best, 3), "self": best >= SC.SFACE_COS})
        why = []
        if not inp:
            why.append("枠の中でボールがリングを通る所がない（R7）")
        if r.get("window_shift") and r["window_shift"]["to_x"] is None:
            why.append(f"得点の数字が決まる瞬間のリングを隠す（R7）: 重なり {cover}・枠を横にずらしても {NUM_COVER_MAX} 未満にならない")
        if ep["ends_after_play"] is not True:
            why.append("決まった後まで場面が続かない（R2）")
        if ang is not True:
            why.append(f"アングル（R1）: 場面 {ng}・決まる瞬間 {png}・リング幅 {hw}")
        if why:
            r["why"] = "・".join(why)
            return out
        r["ok"] = True
        return out
    out["judged"] = {"why": "どの場面にもリング通過が見つからない（R7）"}
    return out


def plan_speed(a, end, pass_end, sfps):
    """[(from, to, speed)]。7秒以上なら等速、足りなければ決まる所だけ 0.5倍"""
    L = end - a
    if L >= SC_MIN_TOTAL[0]:
        if L > SC_MAX_TOTAL[0]:
            a = end - SC_MAX_TOTAL[0]
        return [(a, end, 1.0)], None
    if sfps < SLOW_MIN_FPS:
        return None, f"{L:.2f}秒で7秒に届かず、元が {sfps:.1f}fps で 0.5倍にすると同じコマが並ぶ（R5）"
    need = TARGET - L          # 0.5倍にすると、その区間の長さだけ伸びる
    s1 = min(end, pass_end + 0.07)
    s0 = max(a, s1 - min(SLOW_MAX, need))
    if L + (s1 - s0) < SC_MIN_TOTAL[0]:
        return None, f"決まる所を 0.5倍にしても {L + (s1 - s0):.2f}秒で7秒に届かない"
    segs = [(a, s0, 1.0), (s0, s1, SLOW), (s1, end, 1.0)]
    return [s for s in segs if s[1] - s[0] > 0.02], None


SC_MIN_TOTAL, SC_MAX_TOTAL = [7.0], [10.0]


def build(SC, path, win, segs, out):
    x, y, w, h = win
    parts = []
    for k, (s0, s1, sp) in enumerate(segs):
        parts.append(f"[0:v]trim=start={s0:.4f}:end={s1:.4f},setpts={1 / sp:g}*(PTS-STARTPTS),"
                     f"crop={w}:{h}:{x}:{y},scale={SC.W}:{SC.H}:flags=lanczos,setsar=1[v{k}]")
    fc = ";".join(parts) + ";" + "".join(f"[v{k}]" for k in range(len(segs))) + \
        f"concat=n={len(segs)}:v=1:a=0,fps={SC.FPS}[out]"
    r = SC.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", path, "-filter_complex", fc,
                "-map", "[out]", "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", "-r", str(SC.FPS), out],
               timeout=900)
    if r.returncode != 0:
        raise SC.NoClip(f"切り出し失敗: {r.stderr[-300:]}")


def make_alt(SC, aid, game, work, ref):
    """rec の一部（ok=True の時は clip つき）を返す。作れなければ NoClip（e.alt に記録）"""
    SC_MIN_TOTAL[0], SC_MAX_TOTAL[0] = SC.MIN_TOTAL, SC.MAX_TOTAL
    cands, found, meta = search(SC, game)
    alt = {"search": found, **meta, "tried": []}
    SC.log(f"  alt: 題に本人の名前 {len(found)}件 → その試合の時間内 {len(cands)}件（{meta['window_utc']}）")
    for f in cands[:CANDS]:
        t = {"id": f["id"], "kind": f["kind"], "title": f["title"], "url": f["url"]}
        alt["tried"].append(t)
        try:
            src = download(SC, f, work)
            sw, sh, sfps, sdur = SC.probe(src)
            t["size"], t["fps"], t["dur"] = f"{sw}x{sh}", round(sfps, 3), round(sdur, 2)
            if sh < 1280:
                raise SC.NoClip(f"元動画が {sw}x{sh}（縦 1280 未満）")
            jd = judge_one(SC, src, sw, sh, sfps, sdur, ref, work)
            t["judge"] = jd
            j = jd.get("judged") or {}
            if not j.get("ok"):
                raise SC.NoClip(j.get("why") or "条件を満たさない")
            pass_end = (j["pass_end_in_window"] or j["pass_in_window"])[-1]
            segs, why = plan_speed(j["a"], j["end_at"], pass_end, sfps)
            if segs is None:
                raise SC.NoClip(why)
            t["segments"] = [[round(s0, 3), round(s1, 3), sp] for s0, s1, sp in segs]
            clip = os.path.join(work, f"clip_{aid}.mp4")
            build(SC, src, j["window"], segs, clip)
            frames = SC.nb_frames(clip)
            allocr = SC.score_hide.ocr_all_frames(clip, work, game.get("abbrs") or [], SC.FPS)
            seg = SC.clip_segments(clip)
            fz = SC.freeze_count(clip)
            same, dmin = SC.min_frame_diff(clip)
            txt = SC.burned_text(clip, work, frames / SC.FPS)
            # 中継スコアバーは何コマも続けて映る。前後 ISO_GAP コマに他の当たりが無い1コマだけの読み（1322 tt: 会場の
            # ショットクロック・模様を「7.7」「4.4」と1コマずつ読んだ）は数えず、記録して画像係の目視に回す
            hf = sorted(int(k) for k in allocr["hits"])
            iso = [k for k in hf if not any(0 < abs(k - o) <= ISO_GAP for o in hf)]
            real = {k: v for k, v in allocr["hits"].items() if int(k) not in iso}
            checks = {"frames": frames, "seconds": round(frames / SC.FPS, 3),
                      "segments_sec": seg, "R6_all_ge_2s": all(x >= SC.MIN_SHOT for x in seg),
                      "R5a_freezedetect": fz, "R5b_same_frames": same, "R5b_min_diff": round(dmin, 3),
                      "R9d_scorebar_ocr_all_frames": {"frames": allocr["frames"], "hit_frames": len(real),
                                                      "isolated_1frame_hits": {str(k): allocr["hits"][k] for k in allocr["hits"]
                                                                               if int(k) in iso}},
                      "burned_text_ocr": txt}
            t["checks"] = checks
            ok = checks["R6_all_ge_2s"] and fz == 0 and same == 0 and not txt and not real \
                and SC.MIN_TOTAL <= checks["seconds"] <= SC.MAX_TOTAL + 0.5
            if not ok:
                raise SC.NoClip(f"clip の機械チェック不合格: {checks}")
            x, y, w, h = j["window"]
            return {"ok": True, "clip": os.path.abspath(clip), "alt": alt,
                    "source": {"url": f["url"], "channel": "NBA（TikTok）" if f["kind"] == "tiktok" else "NBA（YouTube Shorts）",
                               "title": f["title"], "posted": f.get("posted"), "size": f"{sw}x{sh}",
                               "fps": round(sfps, 3)},
                    "shots_used": [{"i": j["shot"], "src_from": j["a"], "src_to": j["end_at"],
                                    "window": [x, y, w, h], "zoom": round(1920 / h, 3), "fill": [],
                                    "scorebar": "なし", "speed": t["segments"], "ring_pass": j["pass_in_window"]}],
                    "detect": {"on": True, "model": "score_detect.py（OWLv2＋open_clip ViT-L-14）",
                               "angle_ng": j["angle_ng"], "angle_pass_ng": j["angle_pass_ng"],
                               "hoop_w_pass": j["hoop_w_pass"], "self_cos_max": j["self_cos_max"]},
                    "speed": "決まる所だけ 0.5倍" if any(s[2] != 1.0 for s in segs) else "等速",
                    "checks": checks,
                    "unverified": [
                        "R1 アングル: 判定モデル（CLIP の場面全体と決まる瞬間）。目視ではない",
                        "R4 0.5倍の始まり: ネットを抜ける所の最大3.1秒前から（踏み切りの検出はしていない）",
                        "R8 主役が本人か: 題に本人の名前がある NBA 公式の単発（顔照合は記録だけ）",
                        "R9 その試合か: 投稿時刻がその試合の開始〜同じチームの次の試合の開始の間（画面の相手・日付は見ていない）",
                        "R9-d スコアバー: 1コマだけの OCR の読み（isolated_1frame_hits）は数えていない。そのコマは目視で確かめる",
                    ]}
        except SC.NoClip as e:
            t["why"] = str(e)[:300]
            SC.log(f"  alt ✗ {f['kind']} {f['id']}: {e}")
    err = SC.NoClip("公式 TikTok / Shorts の単発で条件を満たすものが無い" if cands else
                    "公式 TikTok / Shorts にその試合の本人の単発が見つからない")
    err.alt = alt
    raise err
