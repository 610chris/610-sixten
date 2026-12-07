"""推移リールの背景写真を選ぶ（その動画で1位になる選手の人数ぶん）。

写真は NBA写真ライブラリ（photolib_index.json・各チーム公式IG等）だけから取る。
2026-10-05 クリス指示「リールに関しては権利持ってるから画像権利フリーの画像なんか使ってほしくない」
（video_input.py の方針）に合わせ、Wikimedia Commons と NBA.com の選手顔写真は使わない。
並べ替え・除外は video_input.route_library と同じ（顔写真URL・焼き込み文字・文字未確認の写真は除外、
本人照合 subject_check を通す）。違うのは切り抜き方だけ: 推移型は写真を全面に敷き、頭の中心を
画面 (925,335) に置く（RaceVideo.tsx FACE_AT）。その時に画面 1080x1920 を全部覆える写真だけ採る。

出力: journal_video/src/race-photos.json（RaceVideo が import）と public/assets/race/<key>.jpg
"""
import io, json, os, re, sys
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import video_input as VI  # noqa: E402  （読むだけ・関数を借りる。import に副作用なし）
from pick_commons_photo import detect_face  # noqa: E402
from PIL import Image, ImageOps  # noqa: E402

ROOT = os.path.dirname(HERE)
VIDEO = os.path.join(ROOT, "journal_video")
OUT_JSON = os.path.join(VIDEO, "src", "race-photos.json")
OUT_DIR = os.path.join(VIDEO, "public", "assets", "race")
FACE_AT = (925, 335)        # RaceVideo.tsx と同じ
SCREEN = (1080, 1920)
FACE_PX = 179               # デモ（v7A）の顔の高さ（画面px・顔検出の枠）
FACE_PX_MAX = FACE_PX * 1.35  # 全面を覆うために寄せた結果、顔がこれより大きくなる写真は使わない。1.35倍(242px)で顔の枠は y≈236〜478・x≈825〜1025＝見出し(x≤795)と進行バー(y≈500)にかからない
HEAD_UP = 0.11              # 頭の中心 = 顔枠の中心から顔の高さ×これだけ上（デモ写真の実測）
MAX_UPSCALE = 2.0           # 元写真をこれ以上拡大しない（video_input の MIN_CROP_H_SOURCE=1000→1920 と同程度）
MAX_TRY = 15
OTHER_FACE_SCORE = 0.5   # 主役以外の顔を探す時の顔検出のしきい値
OTHER_FACE_MIN = 40      # 画面上この高さ(px)以上の他人の顔が入る写真は使わない（遠くの観客の小さい顔は数えない）
MAX_AGE_DAYS = 200          # 所属チーム以外の写真はこれより古いものを使わない（移籍前の恐れ・video_input と同じ）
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
        if not same_team and (e.get("date") or "") < cutoff:
            continue
        order = (not same_team, e["key"].startswith("espn-"), used.get(e["key"], 0), len(ps) > 1,
                 (e.get("credit") or "").startswith("nba "), -int(re.sub(r"\D", "", e.get("date", "")) or 0))
        out.append((order, e))
    return [e for _, e in sorted(out, key=lambda t: t[0])]


def screen_faces(im, W, H, s, hx, hy):
    """写真を動画と同じ位置・倍率に置いた画面（1080x1920）で顔を探す → [(中心x, 中心y, 高さ)] 画面px。
    写真の端で半分切れた顔も、画面に出る形のまま探せる（元写真で探すと見落とした: 工程25 初回）"""
    import cv2, numpy as np
    from pick_commons_photo import YUNET
    left, top = FACE_AT[0] - hx * W * s, FACE_AT[1] - hy * H * s
    scr = im.resize((round(W * s), round(H * s)), Image.LANCZOS).crop(
        (round(-left), round(-top), round(-left) + SCREEN[0], round(-top) + SCREEN[1]))
    arr = np.ascontiguousarray(np.asarray(scr)[:, :, ::-1])
    # 主役以外は見落とす方が困る（横顔・半分切れた顔）ので、video_input の 0.8 より低いしきい値で探す
    det = cv2.FaceDetectorYN.create(YUNET, "", (arr.shape[1], arr.shape[0]), OTHER_FACE_SCORE, 0.3, 5000)
    _, rows = det.detect(arr)
    return [(float(r[0] + r[2] / 2), float(r[1] + r[3] / 2), float(r[3])) for r in (rows if rows is not None else [])]


def place(im, ocr):
    """頭を FACE_AT に置いて全面を覆える倍率を決める → (dict, 説明) / (None, 理由)"""
    W, H = im.size
    face = detect_face(im, with_size=True)
    if not face:
        return None, "顔が検出できない"
    fx, fy, fh = (float(v) for v in face)
    hx, hy = fx, fy - HEAD_UP * fh
    if not (0 < hx < 1 and 0 < hy < 1):
        return None, "頭の位置が写真の外"
    face_px = fh * H
    s = max(FACE_PX / face_px,
            FACE_AT[0] / (hx * W), (SCREEN[0] - FACE_AT[0]) / ((1 - hx) * W),
            FACE_AT[1] / (hy * H), (SCREEN[1] - FACE_AT[1]) / ((1 - hy) * H))
    if face_px * s > FACE_PX_MAX:
        return None, f"全面を覆うと顔が大きすぎる（{face_px * s:.0f}px>{FACE_PX_MAX:.0f}）"
    if s > MAX_UPSCALE:
        return None, f"拡大しすぎ（{s:.2f}倍）"
    # 主役以外の顔（隣の選手・スタッフ・観客の手前の人）が画面に入る写真は使わない。見出し・表の文字が顔にかかるため
    # （工程25の初回: メディアデーの3人写真で、中央の人の顔に見出しが重なった）
    main_y = FACE_AT[1] + HEAD_UP * face_px * s
    for sx, sy, sh in screen_faces(im, W, H, s, hx, hy):
        if abs(sx - FACE_AT[0]) < 0.6 * face_px * s and abs(sy - main_y) < 0.6 * face_px * s:
            continue  # 主役の顔
        if sh >= OTHER_FACE_MIN:
            return None, f"主役以外の顔が画面に入る（{sx:.0f},{sy:.0f}・{sh:.0f}px）"
    # 画面に見える範囲（写真比）に焼き込み文字が無いか
    x0, y0 = (0 - (FACE_AT[0] - hx * W * s)) / (W * s), (0 - (FACE_AT[1] - hy * H * s)) / (H * s)
    box = (x0, y0, x0 + SCREEN[0] / (W * s), y0 + SCREEN[1] / (H * s))
    t = VI.overlay_text(ocr or [], box)
    if t:
        return None, f"文字入り「{t}」"
    return {"w": round(W * s, 1), "ar": H / W, "fx": round(hx, 4), "fy": round(hy, 4)}, \
        f"元{W}x{H}・{s:.2f}倍・顔{face_px * s:.0f}px"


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
        spec, how = place(im, e.get("ocr"))
        if spec is None:
            log(f"    不採用({how}) {e['key']}")
            continue
        ok, why = VI.subject_check(im, [name])
        if not ok:
            log(f"    不採用({why}) {e['key']}")
            continue
        os.makedirs(OUT_DIR, exist_ok=True)
        fn = f"{e['key']}.jpg"
        if im.width > spec["w"]:  # 縮小して置く（容量を減らす・見た目は同じ）
            im = im.resize((round(spec["w"]), round(spec["w"] * spec["ar"])), Image.LANCZOS)
        im.save(os.path.join(OUT_DIR, fn), quality=90)
        spec.update(src=f"assets/race/{fn}", credit=VI.video_credit(e.get("credit") or ""))
        log(f"    採用 {e['key']} {e.get('team')} {e.get('date')} {how} {why}")
        return spec, {"key": e["key"], "team": e.get("team"), "date": e.get("date"), "credit": e.get("credit"),
                      "how": f"{how} {why}"}
    return None, None


def build(cuts, used=None):
    """cuts: race_cuts.ts の出力の cuts（1位の選手の順）→ (photos, 記録)。最初の1位が取れなければ (None, 記録)"""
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
