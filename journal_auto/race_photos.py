"""推移リールの背景写真を選ぶ（その動画で1位になる選手の人数ぶん）。

写真は NBA写真ライブラリ（photolib_index.json・各チーム公式IG等）だけから取る。
2026-10-05 クリス指示「リールに関しては権利持ってるから画像権利フリーの画像なんか使ってほしくない」
（video_input.py の方針）に合わせ、Wikimedia Commons と NBA.com の選手顔写真は使わない。
並べ替え・除外は video_input.route_library と同じ（顔写真URL・焼き込み文字・文字未確認の写真は除外、
本人照合 subject_check を通す）。違うのは置き方: 工程26から写真ごとに、文字と重ならない頭の位置（ANCHORS）と
大きさを選ぶ（place）。全面を覆うと顔が大きすぎる写真は、小さめに置いて空きを同じ写真の拡大ぼかし（暗め）で埋めた
1枚（1080x1920）にする。主役以外の顔も文字の下に入らない置き方だけ採る。

出力: journal_video/src/race-photos.json（RaceVideo が import）と public/assets/race/<key>.jpg
"""
import io, json, os, re, sys
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import video_input as VI  # noqa: E402  （読むだけ・関数を借りる。import に副作用なし）
from pick_commons_photo import detect_face  # noqa: E402
from PIL import Image, ImageFilter, ImageOps  # noqa: E402

ROOT = os.path.dirname(HERE)
VIDEO = os.path.join(ROOT, "journal_video")
OUT_JSON = os.path.join(VIDEO, "src", "race-photos.json")
OUT_DIR = os.path.join(VIDEO, "public", "assets", "race")
FACE_AT = (925, 335)        # 頭の既定位置（RaceVideo.tsx と同じ）。工程26から写真ごとに ANCHORS から選ぶ
SCREEN = (1080, 1920)
FACE_PX = 179               # デモ（v7A）の顔の高さ（画面px・顔検出の枠）
FACE_PX_MAX = FACE_PX * 1.35  # 顔がこれより大きくなる置き方は使わない（cover で超える写真は fit＝小さめ＋ぼかしで埋める）
FACE_PX_MIN = FACE_PX * 0.7   # これより小さく置かない（主役が分からなくなる）
FACE_TARGETS = (FACE_PX, FACE_PX * 0.85, FACE_PX * 0.7)
FACE_W = 0.9                # 顔の枠の幅＝高さ×これ（YuNet の枠は幅≒高さ×0.75〜0.85。広めに見る）
ZOOM_END = 1.06             # RaceVideo の背景の拡大（1→1.06・頭の位置が中心）
# 文字・棒・ロゴの範囲（画面px・x0,y0,x1,y1）。文字だけの書き出し（RACE_LAYER=text）900フレームの和を実測し14px足した。
# 主役の顔も主役以外の顔もここに入れない。y1452〜1583 は出典（写真のクレジット行が増える分も含む）
TEXT_RECTS_BASE = (
    (421, 152, 659, 205),    # RANKING（実測 435-645 × 166-191）
    (274, 227, 804, 360),    # 見出し2行（実測 288-790 × 241-346）
    (354, 374, 729, 501),    # 日付（実測 368-715 × 388-487）
    (46, 482, 1041, 553),    # 期間バーと端の日付（実測 60-1019 × 496-539）
    (46, 588, 1041, 1468),   # 表・棒・数字・締めの文字・ロゴ（実測 65-1027 × 602-1454。棒は日によって伸びるので右端は広め）
    (46, 1452, 1034, 1583),  # 出典（実測 211-869 × 1494-1569＋写真の行）
)
TEXT_RECTS = TEXT_RECTS_BASE  # build() がテーマの見出しの長さで [1] を広げる
# 頭を置く候補（画面px）。右上（今まで）→右上の上下→左上。主役の顔は TEXT_RECTS に入らない所だけ使う
ANCHORS = [(925, 335), (925, 310), (925, 290), (945, 335), (905, 335), (925, 270), (940, 250),
           (155, 335), (155, 310), (155, 290), (135, 335), (175, 335), (155, 270), (140, 250)]
MAX_PLANS = 40              # 顔検出まで進める置き方の数（1枚あたり）
BLUR = 50                   # fit の空きを埋める拡大ぼかし（同じ写真を cover で拡大して強くぼかす）
BLUR_DIM = 1.0              # 空きの明るさ。工程28: 0.55 だと動画側の DIM・スクリムと重なって真っ暗になり、前面だけ明るい長方形に見えたので
                            # 前面写真と同じ明るさ（明るさの処理は動画側の DIM・スクリムで前面と一緒にかける）
FEATHER = 72                # 前面写真の縁（画面の内側にある辺だけ）をこの幅(px)でぼかし層へなじませる
HEAD_UP = 0.11              # 頭の中心 = 顔枠の中心から顔の高さ×これだけ上（デモ写真の実測）
MAX_UPSCALE = 2.0           # 元写真をこれ以上拡大しない（video_input の MIN_CROP_H_SOURCE=1000→1920 と同程度）
MAX_TRY = 15
OTHER_FACE_SCORE = 0.3   # 主役以外の顔を探す時の顔検出のしきい値（工程26: 0.5 だと置き方を選ぶ時に 0.41 で見落とし、書き出した動画の暗転込みのコマでは 0.5 超で出た顔があったため下げた）
OTHER_FACE_MIN = 40      # 画面上この高さ(px)以上の他人の顔は文字の下に入れない（遠くの観客の小さい顔は数えない）
MAX_AGE_DAYS = 200          # 所属チーム以外の写真はこれより古いものを使わない（移籍前の恐れ・video_input と同じ）
ALLOW_OTHER_TEAM = False    # 工程38: 他チームの公式アカウントの写真は使わない（所属違いのユニフォームの恐れ）。True で工程37までの動き
# ESPN の略称 → 写真ライブラリの略称
TEAM_LIB = {"NY": "NYK", "GS": "GSW", "SA": "SAS", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS"}


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def candidates(name, team, used):
    lib = json.load(open(VI.LIBRARY, encoding="utf-8")).get("items") or []
    want = VI.norm_name(name)
    lib_team = TEAM_LIB.get(team, team)
    cutoff = (date.today() - timedelta(days=MAX_AGE_DAYS)).isoformat()
    out = []
    for e in lib:
        if VI.HEADSHOT.search(e.get("url", "")) or VI.HEADSHOT.search(e.get("source_url", "")):
            continue
        if e.get("text") or (VI.OVERLAY_ACCOUNTS.search(e.get("credit") or "") and e.get("text") is not False):
            continue
        if "ocr" not in e or e.get("team") in VI.KICKS_LIBRARY_TEAMS:
            continue
        ps = {VI.norm_name(p) for p in e.get("players") or []}
        if want not in ps:
            continue
        same_team = e.get("team") == lib_team
        if not same_team and not ALLOW_OTHER_TEAM:
            continue  # 工程38: 投稿したチーム（e.team）が今の所属（ESPN）と違う写真は使わない（移籍前のユニフォームの恐れ・目で見ないと分からないので外す）
        if not same_team and (e.get("date") or "") < cutoff:
            continue
        order = (not same_team, e["key"].startswith("espn-"), used.get(e["key"], 0), len(ps) > 1,
                 (e.get("credit") or "").startswith("nba "), -int(re.sub(r"\D", "", e.get("date", "")) or 0))
        out.append((order, e))
    return [e for _, e in sorted(out, key=lambda t: t[0])]


def _hit(b, rects):
    return any(b[0] < r[2] and b[2] > r[0] and b[1] < r[3] and b[3] > r[1] for r in rects)


def _zoomed(box, ax, ay):
    """顔の枠が、動画の拡大（頭の位置を中心に 1→ZOOM_END）で動く範囲全部を囲む枠"""
    x0, y0, x1, y1 = box
    z = ZOOM_END
    return (min(x0, ax + z * (x0 - ax)), min(y0, ay + z * (y0 - ay)),
            max(x1, ax + z * (x1 - ax)), max(y1, ay + z * (y1 - ay)))


def _faces(scr):
    """画面（1080x1920 の PIL）で顔を探す → [(x0,y0,x1,y1)]。主役以外は見落とす方が困るので低いしきい値 OTHER_FACE_SCORE"""
    import cv2, numpy as np
    from pick_commons_photo import YUNET
    arr = np.ascontiguousarray(np.asarray(scr)[:, :, ::-1])
    det = cv2.FaceDetectorYN.create(YUNET, "", (arr.shape[1], arr.shape[0]), OTHER_FACE_SCORE, 0.3, 5000)
    _, rows = det.detect(arr)
    return [(float(r[0]), float(r[1]), float(r[0] + r[2]), float(r[1] + r[3])) for r in (rows if rows is not None else [])]


def _feather_mask(size, left, top):
    """前面写真の縁のなじませ用マスク。画面の内側に来る辺だけ FEATHER px で 0→255 に上げる（画面の外に出る辺はそのまま）"""
    import numpy as np
    w, h = size
    xs, ys = np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32)
    ax, ay = np.ones(w, np.float32), np.ones(h, np.float32)
    if left > 0:
        ax = np.minimum(ax, (xs + 0.5) / FEATHER)
    if left + w < SCREEN[0]:
        ax = np.minimum(ax, (w - xs - 0.5) / FEATHER)
    if top > 0:
        ay = np.minimum(ay, (ys + 0.5) / FEATHER)
    if top + h < SCREEN[1]:
        ay = np.minimum(ay, (h - ys - 0.5) / FEATHER)
    ax, ay = np.clip(ax, 0, 1), np.clip(ay, 0, 1)
    m = np.outer(ay, ax)
    m = m * m * (3 - 2 * m)  # なめらかに（smoothstep）
    return Image.fromarray((m * 255).round().astype(np.uint8), "L")


def _screen(im, s, left, top, fit):
    """写真を倍率 s・左上 (left, top) で置いた画面 1080x1920。fit=True なら空いた所を同じ写真を cover で拡大した強いぼかしで埋め、
    前面写真の縁は FEATHER px のグラデーションでぼかし層になじませる（工程28: くっきりした縁・暗い空きをやめた）"""
    W, H = im.size
    fg = im.resize((max(1, round(W * s)), max(1, round(H * s))), Image.LANCZOS)
    if fit:
        bg = ImageOps.fit(im, SCREEN, Image.LANCZOS).filter(ImageFilter.GaussianBlur(BLUR))
        if BLUR_DIM != 1.0:
            bg = Image.eval(bg, lambda v: int(v * BLUR_DIM))
        bg.paste(fg, (round(left), round(top)), _feather_mask(fg.size, round(left), round(top)))
        return bg
    bg = Image.new("RGB", SCREEN)
    bg.paste(fg, (round(left), round(top)))
    return bg


def _plans(fp, hx, hy, W, H):
    """置き方の候補（安い順）: (費用, mode, 倍率, 頭の画面位置ax, ay, 顔の画面px)。
    cover=全面を覆う（今まで通り）・fit=小さめに置いて空きを拡大ぼかしで埋める（cover だと顔が大きすぎる写真用）"""
    out = []
    for ax, ay in ANCHORS:
        cover_s = max(ax / (hx * W), (SCREEN[0] - ax) / ((1 - hx) * W), ay / (hy * H), (SCREEN[1] - ay) / ((1 - hy) * H))
        for t in FACE_TARGETS:
            s = max(t / fp, cover_s)
            dist = ((ax - FACE_AT[0]) ** 2 + (ay - FACE_AT[1]) ** 2) ** 0.5
            out.append((abs(fp * s / FACE_PX - 1) * 4 + dist / 400, "cover", s, ax, ay, fp * s))
            s = t / fp
            if s < cover_s:  # 全面を覆わない大きさ＝fit
                out.append((10 + abs(t / FACE_PX - 1) * 4 + dist / 400, "fit", s, ax, ay, t))
    seen, uniq = set(), []
    for p in sorted(out):
        k = (p[1], round(p[2], 3), p[3], p[4])
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


def place(im, ocr):
    """頭を置く位置・大きさ・置き方（cover/fit）を写真ごとに選ぶ → (dict, 説明, 画面画像) / (None, 理由, None)
    条件（全部満たす置き方のうち一番安いもの）:
      - 主役の顔の枠が、文字（見出し・日付・期間バー・表・棒・数字・締めの文字・ロゴ・出典）の範囲 TEXT_RECTS と重ならない
      - 主役以外の顔（画面上 OTHER_FACE_MIN px 以上）も TEXT_RECTS と重ならない（動画の拡大 1→1.06 で動く範囲込み）
      - 顔の大きさ FACE_PX_MIN〜FACE_PX_MAX・元写真の拡大 MAX_UPSCALE 倍まで・見える範囲に焼き込み文字なし"""
    W, H = im.size
    face = detect_face(im, with_size=True)
    if not face:
        return None, "顔が検出できない", None
    fx, fy, fh = (float(v) for v in face)
    hx, hy = fx, fy - HEAD_UP * fh
    if not (0 < hx < 1 and 0 < hy < 1):
        return None, "頭の位置が写真の外", None
    fp = fh * H
    why = {}
    tried = 0
    for cost, mode, s, ax, ay, fpx in _plans(fp, hx, hy, W, H):
        if fpx > FACE_PX_MAX + 0.5:
            why.setdefault("顔が大きすぎる", f"{fpx:.0f}px>{FACE_PX_MAX:.0f}")
            continue
        if fpx < FACE_PX_MIN - 0.5:
            continue
        if s > MAX_UPSCALE:
            why.setdefault("拡大しすぎ", f"{s:.2f}倍")
            continue
        cx, cy = ax, ay + HEAD_UP * fpx  # 顔の枠の中心（画面）
        main = _zoomed((cx - FACE_W * fpx / 2, cy - fpx / 2, cx + FACE_W * fpx / 2, cy + fpx / 2), ax, ay)
        if main[0] < 0 or main[1] < 0 or main[2] > SCREEN[0] or _hit(main, TEXT_RECTS):
            continue
        left, top = ax - hx * W * s, ay - hy * H * s
        # 見える範囲（写真比）に焼き込み文字が無いか
        box = (max(0, -left) / (W * s), max(0, -top) / (H * s),
               min(W * s, SCREEN[0] - left) / (W * s), min(H * s, SCREEN[1] - top) / (H * s))
        t = VI.overlay_text(ocr or [], box)
        if t:
            why.setdefault("文字入り", t)
            continue
        if tried >= MAX_PLANS:
            break
        tried += 1
        scr = _screen(im, s, left, top, mode == "fit")
        bad = None
        for b in _faces(scr):
            bcx, bcy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if abs(bcx - cx) < 0.6 * fpx and abs(bcy - cy) < 0.6 * fpx:
                continue  # 主役の顔
            if b[3] - b[1] < OTHER_FACE_MIN:
                continue
            if _hit(_zoomed(b, ax, ay), TEXT_RECTS):
                bad = f"({bcx:.0f},{bcy:.0f}・{b[3] - b[1]:.0f}px)"
                break
        if bad:
            why.setdefault("主役以外の顔が文字の下", bad)
            continue
        spec = {"w": round(W * s, 1), "ar": H / W, "fx": round(hx, 4), "fy": round(hy, 4),
                "ax": round(ax), "ay": round(ay), "mode": mode}
        return spec, f"元{W}x{H}・{mode}・{s:.2f}倍・頭({ax},{ay})・顔{fpx:.0f}px", scr
    return None, "置ける位置なし（" + "／".join(f"{k}{v}" for k, v in why.items()) + "）", None


def pick(name, team, used):
    VI.SUBJECT[:] = [name]
    cands = candidates(name, team, used)
    log(f"  写真ライブラリ「{name}」({team}): 候補{len(cands)}")
    for e in cands[:MAX_TRY]:
        try:
            data = VI.http_get(e["url"], 60)
            im = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
        except Exception as ex:  # noqa: BLE001
            log(f"    取得失敗 {e['key']}: {ex}")
            continue
        spec, how, scr = place(im, e.get("ocr"))
        if spec is None:
            log(f"    不採用({how}) {e['key']}")
            continue
        ok, why = VI.subject_check(im, [name])
        if not ok:
            log(f"    不採用({why}) {e['key']}")
            continue
        os.makedirs(OUT_DIR, exist_ok=True)
        fn = f"{e['key']}.jpg"
        if spec["mode"] == "fit":  # 合成済みの1枚（画面と同じ 1080x1920）を全面に敷く。頭の位置はそのまま
            im = scr
            spec.update(w=SCREEN[0], ar=SCREEN[1] / SCREEN[0], fx=round(spec["ax"] / SCREEN[0], 4),
                        fy=round(spec["ay"] / SCREEN[1], 4))
        elif im.width > spec["w"]:  # 縮小して置く（容量を減らす・見た目は同じ）
            im = im.resize((round(spec["w"]), round(spec["w"] * spec["ar"])), Image.LANCZOS)
        im.save(os.path.join(OUT_DIR, fn), quality=90)
        spec.update(src=f"assets/race/{fn}", credit=VI.video_credit(e.get("credit") or ""))
        log(f"    採用 {e['key']} {e.get('team')} {e.get('date')} {how} {why}")
        return spec, {"key": e["key"], "team": e.get("team"), "date": e.get("date"), "credit": e.get("credit"),
                      "how": f"{how} {why}"}
    return None, None


def _text_w(text, px):
    """1行の幅の見積もり（画面px）。全角=1字、半角=0.56字（得点の見出し9字＝504px が実測 502px と合う）"""
    return sum(0.56 if ord(ch) < 0x2000 else 1.0 for ch in text) * px


def header_rect(meta_path=os.path.join(VIDEO, "src", "race-meta.json")):
    """見出し2行の範囲。テーマで見出しの長さが変わるので、得点（実測 288-790）より広い時だけ横に広げる"""
    x0, y0, x1, y1 = TEXT_RECTS_BASE[1]
    try:
        m = json.load(open(meta_path, encoding="utf-8"))
        th = m.get("theme") or {}
        w = max(_text_w(th.get("title", ""), 56), _text_w(f"{m['season']} NBA・{th.get('subtitle', '')}", 28))
    except (OSError, KeyError, ValueError):
        return TEXT_RECTS_BASE[1]
    if w <= 504:  # 得点の見出し（9字＝504px）以下なら今までの実測の範囲のまま
        return TEXT_RECTS_BASE[1]
    half = w / 2 + 14 + 10  # 実測に足した14px＋見積もりの誤差10px
    return (min(x0, int(540 - half)), y0, max(x1, int(540 + half)), y1)


def build(cuts, used=None):
    """cuts: race_cuts.ts の出力の cuts（1位の選手の順）→ (photos, 記録)。最初の1位が取れなければ (None, 記録)"""
    global TEXT_RECTS
    TEXT_RECTS = (TEXT_RECTS_BASE[0], header_rect()) + TEXT_RECTS_BASE[2:]
    log(f"見出しの範囲 {TEXT_RECTS[1]}")
    used = used or {}
    photos, record = {}, []
    for i, c in enumerate(cuts):
        if c["en"] in photos:
            continue
        spec, info = pick(c["en"], c["team"], used)
        record.append({"player": c["en"], "photo": info})
        if spec is None:
            if i == 0:
                log(f"最初の1位 {c['en']} の写真が取れない → 作らない")
                return None, record
            log(f"途中の1位 {c['en']} の写真が無い → 直前の写真のまま")
            continue
        photos[c["en"]] = spec
        used[info["key"]] = used.get(info["key"], 0) + 1
    # 前回の写真ファイルを消して、今回使うものだけ残す
    keep = {os.path.basename(p["src"]) for p in photos.values()}
    for fn in os.listdir(OUT_DIR):
        if fn.endswith(".jpg") and fn not in keep:
            os.remove(os.path.join(OUT_DIR, fn))
    json.dump(photos, open(OUT_JSON, "w"), ensure_ascii=False, indent=1)
    return photos, record


if __name__ == "__main__":
    cuts = json.load(open(sys.argv[1]))["cuts"]
    print(json.dumps(build(cuts), ensure_ascii=False, indent=1))
