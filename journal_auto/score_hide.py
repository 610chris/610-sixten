"""中継スコアバーを消して場面を使う（2026-12-07 クリス決定「スコアバーは隠して使う」）。

score_clip.py の場面選びで「中継スコアバー（OCR で時計・ピリオド）」で落ちた場面について:
  1. バーの位置を出す: 判定と同じ 0.5秒おき OCR の当たりのコマで、帯（下・上）を OCR（tsv）して語の箱を取り、
     場面の中で動かない輪郭（中継グラフィックの特徴）のかたまりのうち語の箱に重なるものと合わせてバーの箱にする。
  2. 第一案（枠）: 縦 9:16 の枠の位置と拡大（ZOOM_STEPS・上限 ZOOM_MAX）を動かして、バーの箱と重ならない枠を探す。
     ボールがリングを通る時のリングが枠の内側（端から HOOP_MARGIN）にあること。小さい拡大を優先（粗くしない）。
  3. 枠で外せない時: 元の枠のまま、バーの所だけ ffmpeg delogo（周りの映像で埋める）。埋める所がリングにかかる時は使わない。
  4. どちらでも、枠の中で リング通過・決まった後で切れる・アングル（CLIP）・本人照合（顔）を測り直す。満たさなければ弾く。
     中継グラフィック（動かない輪郭）の条件は、バーの箱を除いて同じ式で測り直す（バー以外のグラフィックが残れば弾く）。
  5. 書き出した clip の全コマを OCR し、時計・ピリオド・両チームの略称が1コマでも読めたら、その場面は使わない（score_clip 側）。
"""
import os, re, subprocess
from concurrent.futures import ThreadPoolExecutor

import score_detect as D

ZOOM_MAX = 1.15            # 拡大の上限（全高の枠＝1.00。1.00 で元の画素の 1.78倍、1.15 で 2.04倍＝これより粗くしない）
ZOOM_STEPS = (1.00, 1.05, 1.10, 1.15)
PAD = 0.012                # バーの箱の外側に足す余白（画面の幅・高さに対する割合）
HOOP_MARGIN = 0.10         # 通過の時のリングの中心が、枠の端からこれだけ内側にあること（枠の幅・高さの割合）
BAND_TOP, BAND_BOT = 0.20, 0.70   # バーを探す帯（判定の OCR 帯 上15%・下25% より少し広く）
CLOCK = re.compile(r"\b\d{1,2}:\d{2}\b|\b(1ST|2ND|3RD|4TH|OT)\b|\b\d{1,2}\.\d\b")
VER = "hide_v3"


def _hit_times(hits):
    out = []
    for h in hits:
        m = re.match(r"([\d.]+)s (bot|top)", h)
        if m:
            out.append((float(m.group(1)), m.group(2)))
    return out


def _ocr_tsv(img):
    """BGR 画像を tesseract tsv にかけて [(text, conf, x, y, w, h)]"""
    import cv2
    ok, buf = cv2.imencode(".png", img)
    r = subprocess.run(["tesseract", "stdin", "stdout", "--psm", "11", "tsv"], input=buf.tobytes(),
                       capture_output=True)
    words = []
    for row in r.stdout.decode("utf-8", "ignore").splitlines()[1:]:
        c = row.split("\t")
        if len(c) < 12 or not c[11].strip():
            continue
        try:
            words.append((c[11].strip(), float(c[10]), int(c[6]), int(c[7]), int(c[8]), int(c[9])))
        except ValueError:
            pass
    return words


def _grab(path, t):
    import cv2
    cap = cv2.VideoCapture(path)
    cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
    ok, fr = cap.read()
    cap.release()
    return fr if ok else None


def _static(frames_gray):
    import cv2, numpy as np
    st = np.stack(frames_gray).astype(np.float32)
    sd = st.std(axis=0)
    m = st.mean(axis=0)
    g = np.hypot(cv2.Sobel(m, cv2.CV_32F, 1, 0), cv2.Sobel(m, cv2.CV_32F, 0, 1))
    return (g > 80) & (sd < 6)


def _merge(boxes):
    boxes = [list(b) for b in boxes]
    changed = True
    while changed:
        changed = False
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                if a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]:
                    boxes[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    boxes.pop(j)
                    changed = True
                    break
            if changed:
                break
    return boxes


def locate(path, a, b, hits, sw, sh):
    """バーの箱（元動画の画素 [x0,y0,x1,y1]）のリストと、根拠を返す。見つからなければ []"""
    import cv2, numpy as np
    ht = _hit_times(hits)
    lo, hi = (min(t for t, _ in ht) - 0.3, max(t for t, _ in ht) + 0.3) if ht else (a, b)
    lo, hi = max(a, lo), min(b, hi)
    S = 960 / sw
    fr = [cv2.cvtColor(cv2.resize(f, (960, round(sh * S))), cv2.COLOR_BGR2GRAY) for _, f in D._frames(path, lo, hi, 0.2)]
    if len(fr) < 4:
        fr = [cv2.cvtColor(cv2.resize(f, (960, round(sh * S))), cv2.COLOR_BGR2GRAY) for _, f in D._frames(path, a, b, 0.25)]
    mask = _static(fr) if len(fr) >= 3 else np.zeros((round(sh * S), 960), bool)
    hh = mask.shape[0]
    band = np.zeros_like(mask)
    band[: int(hh * BAND_TOP)] = True
    band[int(hh * BAND_BOT):] = True
    m8 = (mask & band).astype(np.uint8)
    m8 = cv2.morphologyEx(m8, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (41, 15)))
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m8)
    comps = [[s[0] / S, s[1] / S, (s[0] + s[2]) / S, (s[1] + s[3]) / S] for s in stats[1:] if s[4] >= 200]
    # OCR の語の箱（判定で当たったコマ・帯）
    words = []
    for t, name in sorted(set(ht))[:6]:
        f = _grab(path, t)
        if f is None:
            continue
        y0 = int(sh * BAND_BOT) if name == "bot" else 0
        y1 = sh if name == "bot" else int(sh * BAND_TOP)
        crop = cv2.resize(f[y0:y1], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        for txt, conf, x, y, w, h in _ocr_tsv(crop):
            if conf < 30 or not re.search(r"[0-9A-Za-z]", txt):
                continue
            bx = [x / 2, y0 + y / 2, (x + w) / 2, y0 + (y + h) / 2]
            words.append((txt, conf, bx))
    keep = []
    for txt, conf, bx in words:
        clock = bool(CLOCK.search(txt.upper()))
        on_comp = any(bx[0] <= c[2] + 10 and c[0] - 10 <= bx[2] and bx[1] <= c[3] + 10 and c[1] - 10 <= bx[3] for c in comps)
        if clock or (on_comp and (re.search(r"\d", txt) or re.fullmatch(r"[A-Z]{2,4}", txt))):
            keep.append((txt, bx))
    boxes = [bx for _, bx in keep]
    for c in comps:
        if any(bx[0] <= c[2] + 0.02 * sw and c[0] - 0.02 * sw <= bx[2] and bx[1] <= c[3] + 0.02 * sh
               and c[1] - 0.02 * sh <= bx[3] for bx in boxes):
            boxes.append(c)
    if not ht and not boxes:
        # OCR の当たりが無い（中継グラフィックの疑いだけ）場面: 動かない輪郭のかたまりを拡大して OCR し、時計が読めたらバー
        mid = _grab(path, (a + b) / 2)
        for c in sorted(comps, key=lambda c: -(c[2] - c[0]) * (c[3] - c[1]))[:3]:
            if mid is None:
                break
            x0, y0, x1, y1 = [int(v) for v in c]
            sub = mid[max(0, y0 - 6): y1 + 6, max(0, x0 - 6): x1 + 6]
            if sub.size == 0:
                continue
            txt = " ".join(w[0] for w in _ocr_tsv(cv2.resize(sub, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)))
            if CLOCK.search(txt.upper()):
                boxes.append(c)
                keep.append((txt[:40], c))
    if not boxes:
        return [], {"words": [w[0] for w in words][:20], "components": len(comps)}
    px, py = PAD * sw, PAD * sh
    boxes = _merge([[max(0, b_[0] - px), max(0, b_[1] - py), min(sw, b_[2] + px), min(sh, b_[3] + py)] for b_ in boxes])
    return [[int(round(v)) for v in b_] for b_ in boxes], {"words": [k[0] for k in keep][:20], "components": len(comps)}


def _inter(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def find_window(sw, sh, bars, hoops, cx0):
    """バーと重ならず、通過の時のリングが内側にある縦の枠 (x, y, w, h, zoom)。小さい拡大→元の位置に近い順"""
    for z in ZOOM_STEPS:
        h = int(round(sh / z / 2) * 2)
        w = int(round(h * 9 / 16 / 2) * 2)
        best = None
        for y in sorted({0, sh - h, (sh - h) // 2}):
            for x in range(0, sw - w + 1, 4):
                win = (x, y, x + w, y + h)
                if any(_inter(win, b) for b in bars):
                    continue
                if not all(x + HOOP_MARGIN * w <= hx <= x + w - HOOP_MARGIN * w and
                           y + HOOP_MARGIN * h <= hy <= y + h - HOOP_MARGIN * h for hx, hy in hoops):
                    continue
                d = abs(x + w / 2 - cx0)
                if best is None or d < best[0]:
                    best = (d, (x, y, w, h, z))
        if best:
            return best[1]
    return None


def _angle(path, a, b, win, step=0.5):
    import cv2, torch
    from PIL import Image
    model, pre, tf = D._clip()
    x, y, w, h = win
    vals = []
    for t, fr in D._frames(path, a, b, step):
        im = pre(Image.fromarray(cv2.cvtColor(fr[y:y + h, x:x + w], cv2.COLOR_BGR2RGB))).unsqueeze(0).to(D._dev())
        with torch.no_grad():
            f = model.encode_image(im)
            f /= f.norm(dim=-1, keepdim=True)
            p = (100 * f @ tf.T).softmax(-1)[0].cpu().tolist()
        vals.append(round(sum(p[len(D.POS):]), 3))
    m = round(sum(vals) / len(vals), 3) if vals else None
    return m, vals


def _gfx_except(path, a, b, bars, sw, sh):
    """score_clip.static_graphic と同じ式（480x270・上40行/下68行の帯 vs 中段）で、バーの箱を除いて測る"""
    import cv2, numpy as np
    fr = [cv2.cvtColor(cv2.resize(f, (480, 270)), cv2.COLOR_BGR2GRAY).astype(np.float32)
          for _, f in D._frames(path, a, b, max((b - a) / 8, 0.2))]
    if len(fr) < 3:
        return 0.0, 0.0, False
    st = np.stack(fr)
    sd = st.std(axis=0)
    m = st.mean(axis=0)
    edge = (np.hypot(cv2.Sobel(m, cv2.CV_32F, 1, 0), cv2.Sobel(m, cv2.CV_32F, 0, 1)) > 120) & (sd < 4)
    for bx in bars:
        edge[int(bx[1] * 270 / sh): int(np.ceil(bx[3] * 270 / sh)), int(bx[0] * 480 / sw): int(np.ceil(bx[2] * 480 / sw))] = False
    band = np.concatenate([edge[:40].ravel(), edge[202:].ravel()]).mean()
    mid = edge[80:190].mean()
    return round(float(band), 4), round(float(mid), 4), bool(band > 0.004 and band > 3 * mid)


def plan(path, jd, sw, sh, trim, self_cos, sface_cos):
    """1場面の消し方を決めて、枠の中で条件を測り直す。戻り値 dict（ok=True なら使える）"""
    a, b = jd["src_from"] + trim, jd["src_to"] - trim
    hits = jd["values"].get("scorebar_ocr") or []
    r = {"ver": VER, "ok": False, "method": None}
    bars, ev = locate(path, a, b, hits, sw, sh)
    r.update({"bars": bars, "bar_evidence": ev})
    if not bars and ev.get("components"):
        r["why"] = "スコアバーの位置が出せない（動かない輪郭はある）"
        return r
    # バーの語も動かない輪郭も無い＝判定の OCR の当たりが模様の読み違い。元の枠のまま測り直し、
    # 書き出した clip の全コマ OCR（score_clip 側）で文字が無いことを確かめて使う（method "none"）
    no_bar = not bars
    tr = D.track(path, a, b)
    allp = D.ring_passes(tr)
    if not allp:
        r["why"] = "リング通過が見つからない（消す前提の測り直し）"
        return r
    hoops, hboxes = [], []
    for p in allp:
        k = min(range(len(tr)), key=lambda i: abs(tr[i]["t"] - p))
        h = D._smooth_hoop(tr, k)
        if h:
            hoops.append(((h[0] + h[2]) / 2, (h[1] + h[3]) / 2))
            hboxes.append(h)
    cx0 = (jd.get("detect") or {}).get("crop_cx") or sw / 2
    # 通過の時のリングが全部枠に入る枠 → 無ければ最後の通過（切る所を決める通過）のリングだけ入る枠
    win = find_window(sw, sh, bars, hoops, cx0) or (find_window(sw, sh, bars, hoops[-1:], cx0) if len(hoops) > 1 else None)
    fills = []
    if win:
        x, y, w, h, z = win
        r["method"] = "none" if no_bar else ("shift" if z == 1.0 else "zoom")
    else:
        # 枠で外せない → 元の枠のまま、枠にかかるバーの所を周りの映像で埋める
        x, cw = D.crop_box(sw, sh, cx0)
        x, y, w, h, z = x, 0, cw, sh, 1.0
        for bx in bars:
            if not _inter((x, y, x + w, y + h), bx):
                continue
            f = [max(1, bx[0]), max(1, bx[1]), min(sw - 2, bx[2]), min(sh - 2, bx[3])]
            fills.append([f[0], f[1], f[2] - f[0], f[3] - f[1]])
        if any(_inter((fx, fy, fx + fw, fy + fh), hb) for fx, fy, fw, fh in fills for hb in hboxes):
            r["why"] = "枠でバーを外せず、埋めるとリングにかかる"
            return r
        r["method"] = "fill" if fills else ("none" if no_bar else "shift")   # 元の枠にバーがかからないなら埋めない
    r.update({"window": [x, y, w, h], "zoom": z, "fill": fills,
              "upscale": round(1920 / h, 3)})
    # 枠の中で測り直す（リング通過は判定と同じ式で横の枠の中→通過の時のリングの中心が縦も枠の中）
    def _hy_in(t):
        k = min(range(len(tr)), key=lambda i: abs(tr[i]["t"] - t))
        hb = D._smooth_hoop(tr, k)
        return hb is not None and y <= (hb[1] + hb[3]) / 2 <= y + h
    inp = [p for p in D.ring_passes(tr, (x, w)) if _hy_in(p)]
    tr2 = [dict(f, hoop=f["hoop"] if f["hoop"] and x <= (f["hoop"][0] + f["hoop"][2]) / 2 <= x + w
                and y <= (f["hoop"][1] + f["hoop"][3]) / 2 <= y + h else None) for f in tr]
    ep = D.end_point(inp, a, b)
    ng, vals = _angle(path, a, ep["end_at"] or b, (x, y, w, h))
    best = -1.0
    for t, fr in D._frames(path, a, ep["end_at"] or b, 0.25):
        sub = fr[y:y + h, x:x + w].copy()
        for fx, fy, fw, fh in fills:   # 埋める所に映る顔は数えない
            sub[max(0, fy - y): fy - y + fh, max(0, fx - x): fx - x + fw] = 0
        best = max(best, self_cos(sub))
    gb, gm, gfx = _gfx_except(path, a, b, bars, sw, sh)
    det = {"passes": allp, "pass_in_crop": inp, "hoop_seen": round(D.hoop_seen(tr2), 2), "crop_x": x,
           "crop_cx": round(x + w / 2, 1), "score": True if inp else (None if not tr2 else False),
           "angle_ng": ng, "angle_frames": vals, "angle": D.angle_verdict(ng), **ep}
    conds = {"score_through_rim": bool(inp), "ends_after_play": ep["ends_after_play"] is True,
             "angle_4types": det["angle"] is True, "self": best >= sface_cos, "other_gfx_none": not gfx}
    r.update({"detect": det, "self_cos_max": round(best, 3), "gfx_except_bar": [gb, gm, gfx], "conds": conds})
    bad = [k for k, v in conds.items() if not v]
    r["ok"] = not bad
    if bad:
        r["why"] = "枠の中で満たさない: " + "・".join(bad)
    return r


# ---------------- 書き出した clip の全コマ OCR ----------------
def _ocr_frame(args):
    import cv2
    png, words_extra = args
    img = cv2.imread(png)
    if img is None:
        return png, []
    hits = []
    H = img.shape[0]
    parts = [("full", img), ("bot2x", cv2.resize(img[int(H * 0.70):], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)),
             ("top2x", cv2.resize(img[: int(H * 0.25)], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))]
    for name, im in parts:
        ws = _ocr_tsv(im)
        # 「読めた」= 時計の形（11:23）は確信度 30 以上、短い手がかり（OT・1ST・5.9）と略称は 50 以上。
        # 確信度の低い1語・小文字（例: 画面の模様を 'ot' 21〜63 と読む）は読めたと数えない（2026-12-07 1295 で確認）
        for w in ws:
            u = w[0].upper()
            m = CLOCK.search(w[0])   # ピリオド（OT・1ST）は中継の表記どおり大文字だけ数える（小文字 'ot' は模様の読み違い）
            if m and (w[1] >= 50 or (w[1] >= 30 and ":" in m.group(0))):
                hits.append(f"{name}: 時計/ピリオド「{w[0]}」({w[1]:.0f}・{w[2]},{w[3]})")
            if w[1] >= 50 and u.strip(".,:;") in words_extra:
                hits.append(f"{name}: 略称「{w[0]}」({w[1]:.0f})")
    return png, hits


def ocr_all_frames(clip, work, abbrs, fps=30, threads=8):
    """clip の全コマを書き出して OCR（全体・下30%と上25%を2倍）。{コマ番号: [当たり]}"""
    d = os.path.join(work, "allframes_" + os.path.splitext(os.path.basename(clip))[0])
    os.makedirs(d, exist_ok=True)
    for f in os.listdir(d):
        os.remove(os.path.join(d, f))
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", clip, "-q:v", "2",
                    os.path.join(d, "f%05d.jpg")], check=True)
    pngs = sorted(os.path.join(d, f) for f in os.listdir(d))
    ab = {s.upper() for s in abbrs if s}
    with ThreadPoolExecutor(threads) as ex:
        res = list(ex.map(_ocr_frame, [(p, ab) for p in pngs]))
    out = {}
    for p, hits in res:
        if hits:
            out[int(os.path.basename(p)[1:6]) - 1] = hits
    for p in pngs:
        os.remove(p)
    os.rmdir(d)
    return {"frames": len(pngs), "hits": out}
