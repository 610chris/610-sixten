#!/usr/bin/env python3
"""得点型（score）の写真版: スコア・スタッツ・ロゴを選手の顔にかぶせない写真の置き方を決める。

2026-12-06 クリス「もしそのプレイ映像がない場合は多分画像、その試合の画像に写真になってくると思うし、
…その時に顔に被らないようにするのがルールです。」「場所は元のところに戻せ」
「タイミングを変えろなんて言った覚えはない」
→ 文字（ScoreVideo の位置・タイミング）は一切動かさない。写真の方（切り出し位置・拡大）を動かして、
   顔が文字の範囲に入らない切り出しを探す。見つからない写真は使わない（呼び出し側が次の候補へ進む）。

流れ（書き出しの前に自動で走る）:
  1. text_masks(): 同じ props で背景だけ真っ黒にした版を書き出し、全コマの「文字のある画素」を取る
     （ラベル・選手名・下線・相手・得点・スタッツ・ブランドロゴ・クレジットすべて。出る動き・数え上げの
      膨らみも全コマぶん入る）。
  2. detect_faces(): 元の写真の顔を YuNet で全部取る（縮小版と等倍の2段・しきい値0.5）。
  3. fit(): 切り出し（高さ ch・左上 x0,y0）を探す。条件は
     - 全ての顔の範囲（YuNet の枠を FACE_PAD だけ広げた枠。2026-12-07 から左右15%・上15%・下10%）が、
       Ken Burns（1.00→1.06倍・中心基準）の全コマで文字の範囲（16px 余白込み）と重ならない
     - 主役の顔（一番大きい顔／focus_x に近い顔）は全コマで画面内に収まる
     - 元の写真の画素を MAX_UPSCALE（1.65）倍より引き伸ばさない・主役の顔の幅は MIN_MAIN_W_PX（90px）以上
       （2026-12-07 以前は MIN_CH・MIN_CH_RATIO で拡大を絞っていた）
     を満たす中で、できるだけ引き（ch 大）→ 主役の顔が画面の横中央に近い → 元の切り出しから動かさない。
     切り出しだけで置けない寄りの写真は _fit_letterbox(): 写真を画面の幅いっぱいまで縮め（縦は全部見せる）、
     上下の余りを同じ写真の拡大ぼかし（暗く）で埋めて、写真の縦位置と横の切り出しを動かして同じ条件で探す
     （2026-12-07 クリス選択「寄りの写真を縮めて上下を同じ写真のぼかしで埋める置き方」）。
     2026-12-07 メイン判断（クリス「スコアが表示されることによってこの選手の顔に重なってしまう」）: 呼び出し側が
     本人照合（identify_main・SFace）で主役の顔を決めて fit(main=) に渡した時は、文字をよけるのは主役の顔だけ
     （観客・相手・味方の顔は文字がかかってよい）。本人照合で主役が特定できない写真は使わない（video_input 側）。
  4. verify(): 書き出した後、全コマで「顔の範囲 × そのコマの文字の範囲」の重なり画素数を数える（0で合格）。
     顔は ①元写真の検出枠を切り出し＋ズームで写したもの ②仕上がり背景画像を検出し直した枠 の両方で測る。

使い方（単体で試す）:
  python3 score_photo_face.py <props.json> <元写真> <出力背景.jpg> [--focus-x 0.5]
"""

import json, math, os, subprocess, sys, tempfile

import numpy as np
from PIL import Image, ImageOps

HERE = os.path.dirname(os.path.abspath(__file__))
VIDEO = os.path.join(os.path.dirname(HERE), "journal_video")
YUNET = os.path.join(HERE, "models", "face_detection_yunet_2023mar.onnx")

W, H, FPS = 1080, 1920, 30
ZOOM_FROM, ZOOM_TO = 1.0, 1.06      # journal_video/src/timeline.ts BACKGROUND_ZOOM と同じ値
CELL = 4                            # 文字マスクの1マス（px）。4x4 の中に1画素でも文字があれば文字マス
TEXT_TH = 40                        # 黒背景で書き出した時、RGB の最大がこれを超える画素を文字とみなす
TEXT_PAD = 16                       # 文字の範囲の余白（px）
# 2026-12-07 メイン決定(B): 文字をよける顔の範囲の広げ方を狭くする（探す時の合計 左右37%・上57%・下27% →
# 左右21%・上21%・下16%）。守る線は 主役の顔の枠そのもの×文字（16px 余白込み）の重なり0・主役の顔の幅90px以上。
# （以前は FACE_PAD=(0.25, 0.45, 0.15)・FIT_EXTRA=0.12）
FACE_PAD = (0.15, 0.15, 0.10)       # 顔の枠の広げ方（左右・上・下 を顔の幅/高さに対する割合で）
FIT_EXTRA = 0.06                    # 置き方を探す時だけ、さらに四方へ顔の大きさのこの割合を足す。検出の枠はコマごとに
                                    # 数%ぶれる（1304 で書き出し後のコマ検出が背景画像の検出より約8%大きく出た）ので、その吸収ぶん
FACE_SCORE = 0.5
MIN_FACE_PX = 24                    # 仕上がりでこれより小さい顔（観客の米粒など）は数えない（記録はする）
MIN_CH = 700                        # 切り出し高さの下限（元画像px）。これ未満は拡大で眠くなる
MIN_CH_RATIO = 0.45                 # 元の最大切り出し高さに対する下限
# 縮めて上下ぼかし（切り出しだけでは置けない寄りの写真の時だけ）
LB_MIN_MAIN_PX = 90                 # 縮めた後の主役の顔の高さ（px）の下限。これより小さいと誰か分からない
LB_BLUR = 40                        # 上下の余りのぼかし（route_hero_blur と同じ）
LB_DIM = 0.6                        # 上下の余りの明るさ（route_hero_blur と同じ）
# 境目のなじませ（2026-12-07 目視指摘「写真の下端とぼかしの境目が一直線に見える・下のぼかしがほぼ真っ黒」）:
# 上下の余りは写真のその側の端の帯を引き伸ばしてぼかす（境目の両側が同じ色になる）。暗くするのは境目から
# 離れるほど強く（境目では LB_DIM_EDGE・画面の端で LB_DIM）。写真の端は LB_FEATHER px かけてぼかしへ溶かす。
LB_FEATHER = 180                    # 写真の端を溶かす幅（画面 px）。主役の顔はこの幅に入れない
LB_EDGE_BAND = 0.18                 # 上下の余りを作る写真の端の帯の高さ（写真の高さに対する割合）
LB_DIM_EDGE = 0.92                  # 境目での余りの明るさ
LB_DIM_RAMP_MIN = 400               # 余りの暗さを LB_DIM_EDGE→LB_DIM へ変える距離の下限（px・細い余りで急に暗くしない）
# 2026-12-07 メイン指示（写真版 v7・文字を ScoreVideoV2 の大きさにしたら 1317・1321 が置けなくなった → 案B 置き方の条件を緩める）:
# 主役の顔は画面の上（ラベルの左右）か下の空きに入れる。そのための縮め・拡大・位置は自由。守る線は
#  (1) 主役の顔の幅は MIN_MAIN_W_PX 以上（顔が誰か見て分かる大きさ）
#  (2) 元の写真の画素を MAX_UPSCALE 倍より大きく引き伸ばさない（粗くしない）
#  (3) 縮めて上下ぼかしの時は v6 の境目のなじませ（_letterbox_image）を使う
# 以前の拡大の上限（MIN_CH・MIN_CH_RATIO）はこの (2) に置き換えた。
MAX_UPSCALE = 1.65                  # 2026-12-07 メイン決定: 1.6→1.65（1304 v7 の 1.607倍の切り出しが通る）
MIN_MAIN_W_PX = 90


# ---------- 1. 文字の範囲 ----------

def _black_png():
    rel = "assets/journal/auto/_mask_black.png"
    p = os.path.join(VIDEO, "public", rel)
    if not os.path.exists(p):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        Image.new("RGB", (W, H), (0, 0, 0)).save(p)
    return rel


def _black_mp4():
    rel = "video/auto/_mask_black.mp4"
    p = os.path.join(VIDEO, "public", rel)
    if not os.path.exists(p):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=black:s={W}x{H}:r={FPS}",
                        "-t", "1", "-pix_fmt", "yuv420p", p], check=True)
    return rel


def photo_video(bg_path, out_path, frames):
    """写真版を得点の型 V2（ScoreVideoV2・背景は映像だけ）で出すための背景映像を作る。
    仕上がり背景画像（W x H）を、旧 ScoreVideo の Background と同じ Ken Burns（画面中心基準・
    BACKGROUND_ZOOM 1.00→1.06 を全コマで線形）で動かした映像にする。置き方の確認（fit・verify）が
    前提にしているズームと同じなので、顔よけの結果はそのまま効く。"""
    im = Image.open(bg_path).convert("RGB")
    if im.size != (W, H):
        raise RuntimeError(f"背景画像の大きさが {im.size}（{W}x{H} のはず）")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    pr = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-crf", "14",
                           "-preset", "medium", "-pix_fmt", "yuv420p", "-movflags", "+faststart", out_path],
                          stdin=subprocess.PIPE)
    for f in range(frames):
        z = zoom_at(f, frames)
        w, h = W / z, H / z
        box = ((W - w) / 2, (H - h) / 2, (W + w) / 2, (H + h) / 2)
        pr.stdin.write(im.resize((W, H), Image.LANCZOS, box=box).tobytes())
    pr.stdin.close()
    if pr.wait() != 0:
        raise RuntimeError("写真の背景映像の書き出しに失敗")
    return out_path


def text_masks(props, keep_mp4=None):
    """props と同じ文字を黒背景で書き出し、全コマの文字マスク（CELL 単位の bool 配列 [N, H/CELL, W/CELL]）を返す。
    余白 TEXT_PAD は入れない（呼び出し側で dilate）。"""
    import cv2
    p = dict(props)
    if p.get("template") == "score2":
        # 得点の型 V2（ScoreVideoV2）: overlayOnly で背景・暗転・音なしの文字だけを黒の上に描く（テンプレは変えない）。
        # render.ts は props.video の実体を確かめるので、黒い仮の映像を渡す
        p["video"] = _black_mp4()
        p["overlayOnly"] = True
        p.pop("countTick", None)
    else:
        p["background"] = {"type": "image", "src": _black_png()}
    p.pop("bgm", None)
    os.makedirs(os.path.join(VIDEO, "input", "auto"), exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".json", dir=os.path.join(VIDEO, "input", "auto"),
                                     prefix="_mask_", delete=False, encoding="utf-8") as f:
        json.dump(p, f, ensure_ascii=False)
        jpath = f.name
    mp4 = os.path.join(VIDEO, "out", os.path.basename(jpath)[:-5] + ".mp4")
    try:
        subprocess.run(["npx", "tsx", "scripts/render.ts", os.path.relpath(jpath, VIDEO)],
                       cwd=VIDEO, check=True, stdout=subprocess.DEVNULL)
        cap = cv2.VideoCapture(mp4)
        out = []
        while True:
            ok, img = cap.read()
            if not ok:
                break
            m = img.max(axis=2) > TEXT_TH
            out.append(m.reshape(H // CELL, CELL, W // CELL, CELL).any(axis=(1, 3)))
        cap.release()
    finally:
        os.remove(jpath)
        if keep_mp4:
            os.replace(mp4, keep_mp4)
        elif os.path.exists(mp4):
            os.remove(mp4)
    if not out:
        raise RuntimeError("文字マスクの書き出しが空")
    return np.stack(out)


def dilate(mask, px=TEXT_PAD):
    """CELL 単位のマスクを px ぶん太らせる（2D でも 3D[N,...] でも）。"""
    r = math.ceil(px / CELL)
    m = mask.copy()
    for ax in (-2, -1):
        n = m.shape[ax]
        pad = [(0, 0)] * m.ndim
        pad[ax] = (r, r)
        p = np.pad(m, pad)
        acc = np.zeros_like(m)
        for d in range(0, 2 * r + 1):
            sl = [slice(None)] * m.ndim
            sl[ax] = slice(d, d + n)
            acc |= p[tuple(sl)]
        m = acc
    return m


# ---------- 2. 顔 ----------

def _iou(a, b):
    ax2, ay2, bx2, by2 = a[0] + a[2], a[1] + a[3], b[0] + b[2], b[1] + b[3]
    iw = max(0, min(ax2, bx2) - max(a[0], b[0]))
    ih = max(0, min(ay2, by2) - max(a[1], b[1]))
    inter = iw * ih
    return inter / (a[2] * a[3] + b[2] * b[3] - inter + 1e-9)


def detect_faces(im):
    """PIL Image の顔を全部返す [(x, y, w, h, score)]（元画像 px）。縮小版（長辺1024）と等倍の両方で測って合わせる。"""
    import cv2
    rgb = np.asarray(im.convert("RGB"))
    bgr = np.ascontiguousarray(rgb[:, :, ::-1])
    sh, sw = bgr.shape[:2]
    boxes = []
    for s in sorted({min(1.0, 1024 / max(sw, sh)), 1.0}):
        w, h = max(1, round(sw * s)), max(1, round(sh * s))
        img = bgr if s == 1.0 else cv2.resize(bgr, (w, h), interpolation=cv2.INTER_AREA)
        det = cv2.FaceDetectorYN.create(YUNET, "", (w, h), score_threshold=FACE_SCORE)
        _, faces = det.detect(img)
        for f in faces if faces is not None else []:
            b = (float(f[0] / s), float(f[1] / s), float(f[2] / s), float(f[3] / s), float(f[14]))
            if all(_iou(b, o) < 0.3 for o in boxes):
                boxes.append(b)
    return boxes


SFACE = os.path.join(HERE, "models", "face_recognition_sface_2021dec.onnx")
SFACE_TH = 0.363                    # SFace 推奨のコサイン類似度（video_input.FACE_TH と同じ）
ID_MIN_PX = 40                      # 照合に使う顔の幅の下限（照合用に長辺1600へ縮めた時の px・video_input と同じ）
_SF = {}


def face_feats(im):
    """PIL → [(元画像の枠 (x, y, w, h, score), 正規化した SFace 特徴量)]。照合用（長辺1600・しきい値0.5）。"""
    import cv2
    if "rec" not in _SF:
        if not os.path.exists(SFACE):   # 本番（Actions）ではリポジトリに無いので video_input と同じ所から取る
            import urllib.request
            os.makedirs(os.path.dirname(SFACE), exist_ok=True)
            url = ("https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/"
                   "face_recognition_sface_2021dec.onnx")
            with urllib.request.urlopen(url, timeout=120) as r, open(SFACE, "wb") as f:
                f.write(r.read())
        _SF["rec"] = cv2.FaceRecognizerSF.create(SFACE, "")
    rec = _SF["rec"]
    sw, sh = im.size
    s = min(1.0, 1600 / max(sw, sh))
    small = im if s == 1.0 else im.resize((round(sw * s), round(sh * s)), Image.LANCZOS)
    arr = np.ascontiguousarray(np.asarray(small.convert("RGB"))[:, :, ::-1])
    det = cv2.FaceDetectorYN.create(YUNET, "", (arr.shape[1], arr.shape[0]), score_threshold=FACE_SCORE)
    _, rows = det.detect(arr)
    out = []
    for r in rows if rows is not None else []:
        if r[2] < ID_MIN_PX:
            continue
        f = rec.feature(rec.alignCrop(arr, r)).flatten().astype("float32")
        out.append(((float(r[0] / s), float(r[1] / s), float(r[2] / s), float(r[3] / s), float(r[14])),
                    f / (float(np.linalg.norm(f)) + 1e-9)))
    return out


def identify_main(im, refs, faces=None):
    """本人照合で主役の顔を決める（2026-12-07 メイン判断: 文字をよける顔は主役＝本人照合で本人と判定された顔だけ）。
    refs: [(名前, 特徴量)]。返り値 (枠, 名前, 類似度) / 特定できなければ (None, 理由, 一番近かった類似度)。
    枠は detect_faces の枠のうち照合の枠と重なるもの（無ければ照合の枠）。"""
    refs = [(n, r) for n, r in refs if r is not None]
    if not refs:
        return None, "照合用の顔写真なし", None
    best = None
    for box, feat in face_feats(im):
        for n, r in refs:
            sim = float(feat @ r)
            if best is None or sim > best[2]:
                best = (box, n, sim)
    if best is None:
        return None, "照合できる大きさの顔なし", None
    if best[2] < SFACE_TH:
        return None, f"本人と判定できる顔なし（一番近い {best[1]} {best[2]:.2f}<{SFACE_TH}）", best[2]
    box = best[0]
    if faces:
        m = max(faces, key=lambda f: _iou(f, box))
        if _iou(m, box) >= 0.3:
            box = m
    return box, best[1], best[2]


def is_same_face(a, b):
    """同じ顔の枠か（検出し直しのぶれを吸収: 重なり0.3以上 か 片方の中心がもう片方の顔の範囲に入る）。"""
    if _iou(a, b) >= 0.3:
        return True
    for p, q in ((a, b), (b, a)):
        cx, cy = p[0] + p[2] / 2, p[1] + p[3] / 2
        z = face_zone(q)
        if z[0] <= cx <= z[2] and z[1] <= cy <= z[3] and 0.5 <= p[3] / max(q[3], 1e-9) <= 2.0:
            return True
    return False


def face_zone(b, extra=0.0):
    """顔の枠 → 文字を入れてはいけない範囲（髪・あご込み）。extra は探す時の上乗せ（確かめは 0）。"""
    x, y, w, h = b[:4]
    l, t, d = (v + extra for v in FACE_PAD)
    return (x - w * l, y - h * t, x + w * (1 + l), y + h * (1 + d))


# ---------- 3. 置き方 ----------

def zoom_at(frame, n):
    return ZOOM_FROM + (ZOOM_TO - ZOOM_FROM) * min(1.0, frame / max(1, n - 1))


def to_out(rect, x0, y0, ch, z):
    """元画像の矩形 → 仕上がり画面（ズーム z）の矩形。"""
    s = H / ch
    return tuple(c + (v - c) * z for v, c in zip(
        ((rect[0] - x0) * s, (rect[1] - y0) * s, (rect[2] - x0) * s, (rect[3] - y0) * s),
        (W / 2, H / 2, W / 2, H / 2)))


def _cells(r):
    """画面矩形 → マスクのマス範囲（外側に丸める・画面外は切る）。空なら None。"""
    c0 = max(0, math.floor(r[0] / CELL)); c1 = min(W // CELL, math.ceil(r[2] / CELL))
    r0 = max(0, math.floor(r[1] / CELL)); r1 = min(H // CELL, math.ceil(r[3] / CELL))
    if c0 >= c1 or r0 >= r1:
        return None
    return r0, r1, c0, c1


def _rect_sum(ii, r):
    c = _cells(r)
    if c is None:
        return 0
    r0, r1, c0, c1 = c
    return int(ii[r1, c1] - ii[r0, c1] - ii[r1, c0] + ii[r0, c0])


def _integral(mask2d):
    ii = np.zeros((mask2d.shape[0] + 1, mask2d.shape[1] + 1), np.int64)
    ii[1:, 1:] = mask2d.astype(np.int64).cumsum(0).cumsum(1)
    return ii


def pick_main(faces, focus_x=None, sw=None):
    if not faces:
        return None
    if focus_x is not None and sw:
        near = [f for f in faces if abs((f[0] + f[2] / 2) / sw - focus_x) < 0.1]
        if near:
            return max(near, key=lambda f: f[2] * f[3])
    return max(faces, key=lambda f: f[2] * f[3])


def _fit_once(im, union_mask, faces=None, focus_x=None, default_crop=None, main=None):
    """1回ぶんの探索。返り値 (1080x1920 の PIL Image, info) / 置けなければ (None, 理由)。
    main を渡した時（本人照合で決めた主役の顔）は、faces は文字をよける顔（主役の顔とその検出し直しの枠）だけ。"""
    sw, sh = im.size
    faces = detect_faces(im) if faces is None else faces
    if not faces:
        return None, "顔が検出できない（写真版は顔をよける位置を決められない）"
    main = main if main is not None else pick_main(faces, focus_x, sw)
    ii = _integral(union_mask)
    max_ch = min(sh, sw * 16 / 9)
    min_ch = min(max_ch, H / MAX_UPSCALE)          # (2) 元の画素を MAX_UPSCALE 倍より引き伸ばさない
    zones = [face_zone(f, FIT_EXTRA) for f in faces]
    mx, my = main[0] + main[2] / 2, main[1] + main[3] / 2
    best = None
    ch = max_ch
    while ch >= min_ch - 1e-6:
        cw = ch * 9 / 16
        s = H / ch
        if main[2] * s < MIN_MAIN_W_PX:              # (1) 主役の顔が小さすぎる引きは使わない（寄ると大きくなる）
            ch *= 0.97
            continue
        cands = []
        nx, ny = 61, 81
        for yi in range(ny):
            y0 = (sh - ch) * yi / (ny - 1) if sh > ch else 0.0
            for xi in range(nx):
                x0 = (sw - cw) * xi / (nx - 1) if sw > cw else 0.0
                # 主役の顔は最大ズームでも画面内
                r = to_out((main[0], main[1], main[0] + main[2], main[1] + main[3]), x0, y0, ch, ZOOM_TO)
                if r[0] < 0 or r[1] < 0 or r[2] > W or r[3] > H:
                    continue
                ok = True
                for f, z in zip(faces, zones):
                    if f[3] * s < MIN_FACE_PX:
                        continue
                    a = to_out(z, x0, y0, ch, ZOOM_FROM)
                    b = to_out(z, x0, y0, ch, ZOOM_TO)
                    hull = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                    if _rect_sum(ii, hull):
                        ok = False
                        break
                if ok:
                    cx = (mx - x0) * s
                    move = 0.0
                    if default_crop:
                        dx0, dy0, dch = default_crop
                        move = abs((x0 + cw / 2) - (dx0 + dch * 9 / 32)) + abs((y0 + ch / 2) - (dy0 + dch / 2))
                    cands.append((abs(cx - W / 2), move, x0, y0))
            if sh <= ch:
                break
        if cands:
            cands.sort()
            _, _, x0, y0 = cands[0]
            best = (x0, y0, ch)
            break
        ch *= 0.97
    if not best:
        # 寄りの写真（顔が大きい）は切り出しだけでは文字の空きに顔が入らない → 写真を縮めて上下をぼかしで埋める
        out, info = _fit_letterbox(im, ii, faces, main)
        if out is not None:
            return out, info
        return None, (f"顔をよけて置ける切り出しが無い（拡大 {max_ch / min_ch:.2f}倍まで試した）"
                      f"／縮めて上下ぼかしでも置けない（{info}）")
    x0, y0, ch = best
    cw = ch * 9 / 16
    out = im.crop((round(x0), round(y0), round(x0 + cw), round(y0 + ch))).resize((W, H), Image.LANCZOS)
    info = {"src_size": [sw, sh], "crop": [round(x0, 1), round(y0, 1), round(cw, 1), round(ch, 1)],
            "zoom_vs_widest": round(max_ch / ch, 3), "upscale": round(H / ch, 4),
            "faces_src": [[round(v, 1) for v in f] for f in faces],
            "main_face_src": [round(v, 1) for v in main],
            "main_face_out_h_px": round(main[3] * H / ch, 1), "main_face_out_w_px": round(main[2] * H / ch, 1)}
    return out, info


def _fit_letterbox(im, ii, faces, main):
    """縮めてぼかしの余り（2026-12-07 クリス選択「寄りの写真を縮めて上下を同じ写真のぼかしで埋める」）。
    写真を画面を覆う大きさより縮め、余り（上下・2026-12-07 メイン決定(A)からは左右も）を同じ写真の端の帯の
    ぼかしで埋める。写真の位置（上下・左右の余りの配分／画面より大きい向きは切り出し位置）を動かして、
    全ての顔が Ken Burns 全コマで文字の範囲に当たらない置き方を探す。大きい順（余りが少ない順）に試す。
    座標は通常の切り出しと同じ形（crop = x0, y0, cw, ch）で返す。y0（x0）が負＝写真の上（左）にぼかしの余りがある。
    to_out / overlap_per_frame はそのまま使える（写真の画面に出ている所の顔だけを数える）。"""
    sw, sh = im.size
    s_full = max(H / sh, W / sw)    # これ以上大きいと余りが無い（＝通常の切り出しの範囲）
    mx = main[0] + main[2] / 2
    main_fits = False               # 主役の顔だけなら空きに入る置き方があったか（理由を分けて残す）
    s = min(s_full * 0.97, MAX_UPSCALE)
    s_last = s
    while main[2] * s >= MIN_MAIN_W_PX and main[3] * s >= LB_MIN_MAIN_PX:
        s_last = s
        cw, ch = W / s, H / s
        fw, fh = sw * s, sh * s
        xs = _offsets(sw, cw, 41 if fw < W else 61)
        ys = _offsets(sh, ch, 81)
        cands = []
        for y0 in ys:
            top = -y0 * s
            if not _feather_ok(top, fh, H, main[1] * s, (main[1] + main[3]) * s):
                continue
            for x0 in xs:
                left = -x0 * s
                if not _feather_ok(left, fw, W, main[0] * s, (main[0] + main[2]) * s):
                    continue
                r = to_out((main[0], main[1], main[0] + main[2], main[1] + main[3]), x0, y0, ch, ZOOM_TO)
                if r[0] < 0 or r[1] < 0 or r[2] > W or r[3] > H:
                    continue
                ok = True
                for f in sorted(faces, key=lambda f: f is not main):
                    if f[3] * s < MIN_FACE_PX:
                        continue
                    z = face_zone(f, FIT_EXTRA)
                    a = to_out(z, x0, y0, ch, ZOOM_FROM)
                    b = to_out(z, x0, y0, ch, ZOOM_TO)
                    hull = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                    if _rect_sum(ii, hull):
                        ok = False
                        break
                    if f is main:
                        main_fits = True
                if ok:
                    cx = (mx - x0) * s
                    # 主役の顔が横の真ん中 → 写真が画面の真ん中に近い（余りが釣り合う）
                    bal = abs(top + fh / 2 - H / 2) * (fh < H) + abs(left + fw / 2 - W / 2) * (fw < W)
                    cands.append((round(abs(cx - W / 2) / 40), bal, x0, y0))
        if cands:
            cands.sort()
            _, _, x0, y0 = cands[0]
            left, top = -x0 * s, -y0 * s
            rect = [max(0, round(left)), max(0, round(top)), min(W, round(left + fw)), min(H, round(top + fh))]
            return _letterbox_image(im, x0, y0, s), {
                "layout": "letterbox", "src_size": [sw, sh],
                "crop": [round(x0, 1), round(y0, 1), round(cw, 1), round(ch, 1)],
                "photo_band_px": [rect[1], rect[3]],
                "photo_rect_px": rect,
                "margins_px": {"left": rect[0], "right": W - rect[2], "top": rect[1], "bottom": H - rect[3]},
                "photo_scale": round(s, 4), "upscale": round(s, 4), "zoom_vs_widest": round(s / s_full, 3),
                "faces_src": [[round(v, 1) for v in f] for f in faces],
                "main_face_src": [round(v, 1) for v in main],
                "main_face_out_h_px": round(main[3] * s, 1), "main_face_out_w_px": round(main[2] * s, 1)}
        s *= 0.97
    others = sum(1 for f in faces if f is not main and f[3] * s_last >= MIN_FACE_PX)
    if main_fits:
        return None, (f"主役の顔は文字の空きに入るが、ほかの顔（{others}人・他の選手や観客）が写真の中で文字に当たる"
                      f"（主役の顔の幅 {MIN_MAIN_W_PX}px まで縮めた）")
    return None, (f"主役の顔の幅 {MIN_MAIN_W_PX}px まで縮めても（左右・上下の余りあり）主役の顔が文字の空きに入らない"
                  f"（主役の顔 {main[2] * s_last:.0f}x{main[3] * s_last:.0f}px まで）")


def _offsets(src, view, n):
    """写真の一辺 src（元px）を画面の一辺 view（元px）で見る時の、見る位置（元px）の候補。
    src > view なら 0〜src-view（切り出し）、src < view なら -(view-src)〜0（写真の前に余り）。"""
    lo, hi = min(0.0, src - view), max(0.0, src - view)
    if hi - lo < 1e-6:
        return [0.0]
    return [lo + (hi - lo) * i / (n - 1) for i in range(n)]


def _feather_ok(start, size, full, f0, f1):
    """写真の帯 [start, start+size)（画面px）・主役の顔 [f0, f1)（写真の端からの画面px）。
    余りがある側（写真の端が画面の中）では、主役の顔を写真の端を溶かす幅 LB_FEATHER に入れない。"""
    if start > 0.5 and f0 < LB_FEATHER:
        return False
    if start + size < full - 0.5 and f1 > size - LB_FEATHER:
        return False
    return True


def _letterbox_image(im, x0, y0, s):
    """写真（倍率 s）を画面の (−x0·s, −y0·s) に置き、余りを同じ写真のぼかしで埋めた 1080x1920。
    余りは写真のその側の端の帯を引き伸ばしてぼかしたもの（境目の両側が同じ色）。左右の余りを先に作り
    （写真の高さの帯）、その帯の上下の端から上下の余りを作る（角も同じ色でつながる）。暗さは境目から画面の端へ
    LB_DIM_EDGE→LB_DIM。写真の端（余りがある側）は LB_FEATHER px かけてぼかしへ溶かす（一直線の境目を出さない）。
    （v6 の上下のなじませを左右にも同じやり方で広げた・2026-12-07 メイン決定(A)）"""
    from PIL import ImageFilter
    sw, sh = im.size
    # 画面に出る所だけ元の写真から取って拡大
    sx0, sy0 = max(0.0, x0), max(0.0, y0)
    sx1, sy1 = min(float(sw), x0 + W / s), min(float(sh), y0 + H / s)
    L, T = int(round((sx0 - x0) * s)), int(round((sy0 - y0) * s))
    R, B = min(W, int(round((sx1 - x0) * s))), min(H, int(round((sy1 - y0) * s)))
    fg = im.crop((round(sx0), round(sy0), round(sx1), round(sy1))).resize((R - L, B - T), Image.LANCZOS).convert("RGB")
    fw, fh = fg.size
    bw, bh = max(8, int(fw * LB_EDGE_BAND)), max(8, int(fh * LB_EDGE_BAND))
    # 左右の余り（写真の高さぶんの帯）
    strip = Image.new("RGB", (W, fh))
    if L > 0:
        strip.paste(fg.crop((0, 0, bw, fh)).resize((L + LB_BLUR * 2, fh), Image.BILINEAR), (-LB_BLUR * 2, 0))
    if R < W:
        strip.paste(fg.crop((fw - bw, 0, fw, fh)).resize((W - R + LB_BLUR * 2, fh), Image.BILINEAR), (R, 0))
    strip.paste(fg, (L, 0))
    # 上下の余り（左右の余りまで含めた帯の端から）
    canvas = Image.new("RGB", (W, H))
    if T > 0:
        canvas.paste(strip.crop((0, 0, W, bh)).resize((W, T + LB_BLUR * 2), Image.BILINEAR), (0, -LB_BLUR * 2))
    if B < H:
        canvas.paste(strip.crop((0, fh - bh, W, fh)).resize((W, H - B + LB_BLUR * 2), Image.BILINEAR), (0, B))
    canvas.paste(strip, (0, T))
    # 写真の所も含めて全体をぼかす（境目のところでぼかしの色が写真の端の色につながる）
    bg = np.asarray(canvas.filter(ImageFilter.GaussianBlur(LB_BLUR)), dtype=np.float32)
    ys = np.arange(H, dtype=np.float32)[:, None]
    xs = np.arange(W, dtype=np.float32)[None, :]
    # 0=写真の中 → 1=画面の端。余りが細い時（LB_DIM_RAMP_MIN 未満）は暗くなる速さを LB_DIM_RAMP_MIN で頭打ちにする
    # （26px の余りで 0.92→0.6 まで一気に暗くなり、画面の端に暗い帯の段差が出たため。広い余りは v6 と同じ）
    u = np.zeros((H, W), dtype=np.float32)
    if T > 0:
        u = np.maximum(u, np.clip((T - ys) / max(T, LB_DIM_RAMP_MIN), 0, 1) * (ys < T))
    if B < H:
        u = np.maximum(u, np.clip((ys - B) / max(H - B, LB_DIM_RAMP_MIN), 0, 1) * (ys >= B))
    if L > 0:
        u = np.maximum(u, np.clip((L - xs) / max(L, LB_DIM_RAMP_MIN), 0, 1) * (xs < L))
    if R < W:
        u = np.maximum(u, np.clip((xs - R) / max(W - R, LB_DIM_RAMP_MIN), 0, 1) * (xs >= R))

    def ss(x):
        x = np.clip(x, 0, 1)
        return x * x * (3 - 2 * x)

    def edge_alpha(n, a0, a1):
        """1次元: 写真の帯 [a0, a1) の中は1・余りがある側の端から LB_FEATHER px で 0 へ"""
        v = np.arange(n, dtype=np.float32)
        a = ((v >= a0) & (v < a1)).astype(np.float32)
        if a0 > 0:
            a = np.where((v >= a0) & (v < a0 + LB_FEATHER), ss((v - a0) / LB_FEATHER), a)
        if a1 < n:
            a = np.where((v < a1) & (v >= a1 - LB_FEATHER), np.minimum(a, ss((a1 - v) / LB_FEATHER)), a)
        return a

    a = np.minimum(edge_alpha(H, T, B)[:, None], edge_alpha(W, L, R)[None, :])
    # 暗さ: 余りは LB_DIM_EDGE→LB_DIM。写真の中の溶かす幅ではぼかし側を 1→LB_DIM_EDGE へつなぐ
    # （写真の端でぼかしの明るさが 1→0.92 と段で変わり、明るい写真で 13 の段差が出たため・2026-12-07）
    outside = (ys < T) | (ys >= B) | (xs < L) | (xs >= R)
    dim = np.where(outside, LB_DIM_EDGE + (LB_DIM - LB_DIM_EDGE) * u, LB_DIM_EDGE + (1 - LB_DIM_EDGE) * a)
    bg = bg * dim[:, :, None]
    sharp = np.zeros((H, W, 3), dtype=np.float32)
    sharp[T:B, L:R] = np.asarray(fg, dtype=np.float32)
    out = sharp * a[:, :, None] + bg * (1 - a[:, :, None])
    return Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8))


def fit(im, union_mask, faces=None, focus_x=None, default_crop=None, rounds=4, main=None):
    """union_mask: 全コマの文字マスクの和（CELL 単位・余白込み）。
    切り出して拡大すると、元写真では小さくて取れなかった顔（観客など）が取れることがある。
    仕上がり画像で顔を検出し直し、新しく見つかった顔を元写真の座標に戻して足し、もう一度探す（最大 rounds 回）。
    返り値 (1080x1920 の PIL Image, info) / 置けなければ (None, 理由)。
    main を渡すと（本人照合で決めた主役の顔・元画像 px）、文字をよけるのは主役の顔だけ
    （2026-12-07 メイン判断: クリス「スコアが表示されることによってこの選手の顔に重なってしまう」
     「その時に顔に被らないようにするのがルール」＝守るのは主役の選手の顔。観客・相手・味方の顔は文字がかかってよい）。
    """
    all_faces = list(detect_faces(im) if faces is None else faces)
    faces = [main] if main is not None else all_faces
    for k in range(rounds):
        out, info = _fit_once(im, union_mask, faces, focus_x, default_crop, main)
        if out is None:
            return None, info
        x0, y0, _, ch = info["crop"]
        s = ch / H
        ii = _integral(union_mask)
        added = 0
        rect = info.get("photo_rect_px")
        for f in detect_faces(out):
            if rect and not (rect[0] <= f[0] + f[2] / 2 <= rect[2] and rect[1] <= f[1] + f[3] / 2 <= rect[3]):
                # ぼかしの余りの所で取れた顔（ぼけた顔）は写真の座標に戻せない。文字に当たるならこの写真は使わない
                # （主役だけ守る時は、主役の顔は写真の帯の中にあるので、ぼかしの所の顔は主役の顔ではない）
                if main is None and f[3] >= MIN_FACE_PX:
                    zr = face_zone(f)
                    for z in (ZOOM_FROM, ZOOM_TO):
                        r = tuple(c + (v - c) * z for v, c in zip(zr, (W / 2, H / 2, W / 2, H / 2)))
                        if _rect_sum(ii, r):
                            return None, "ぼかしの余りの所に顔が見えて文字に当たる"
                continue
            b = (x0 + f[0] * s, y0 + f[1] * s, f[2] * s, f[3] * s, f[4])
            if main is not None and not is_same_face(b, main):
                continue        # 主役以外の顔（観客・相手・味方）は文字がかかってよい
            # 仕上がりで取れた顔の範囲が文字に当たるなら、元写真で取れた枠と少しずれているだけでも足して探し直す
            # （確かめ overlap_on_output と同じ条件で落ちないように）
            hit = False
            if f[3] >= MIN_FACE_PX:
                zr = face_zone(f, FIT_EXTRA)
                for z in (ZOOM_FROM, ZOOM_TO):
                    r = tuple(c + (v - c) * z for v, c in zip(zr, (W / 2, H / 2, W / 2, H / 2)))
                    hit = hit or bool(_rect_sum(ii, r))
            if hit or all(_iou(b, o) < 0.3 for o in faces):
                faces.append(b)
                added += 1
        info["refit_rounds"] = k + 1
        info["protect"] = "main_only" if main is not None else "all_faces"
        info["faces_detected_src"] = len(all_faces)
        if not added:
            m = info["main_face_src"]
            info["main_face_out"] = [round(v, 1) for v in to_out((m[0], m[1], m[0] + m[2], m[1] + m[3]), x0, y0, ch, 1.0)]
            return out, info
    return None, f"検出し直すたびに新しい顔が出て置き方が決まらない（{rounds}回）"


# ---------- 4. 確かめ ----------

def overlap_per_frame(masks, faces_src, crop, min_face_px=MIN_FACE_PX):
    """全コマ: 各顔の範囲（そのコマのズームで写したもの）とそのコマの文字マス（余白込み）の重なりマス数。"""
    x0, y0, _, ch = crop
    n = masks.shape[0]
    res = []
    for i in range(n):
        z = zoom_at(i, n)
        tot = 0
        for f in faces_src:
            if f[3] * H / ch < min_face_px:
                continue
            c = _cells(to_out(face_zone(f), x0, y0, ch, z))
            if c:
                r0, r1, c0, c1 = c
                tot += int(masks[i, r0:r1, c0:c1].sum())
        res.append(tot)
    return res


def main_out_box(main_face_out):
    """info["main_face_out"]（x1, y1, x2, y2）→ (x, y, w, h)"""
    x1, y1, x2, y2 = main_face_out
    return (x1, y1, x2 - x1, y2 - y1)


def overlap_on_output(masks, bg_out, main_out=None):
    """仕上がり背景画像（1080x1920）で顔を検出し直し、各コマのズームで写して重なりマス数を数える。
    main_out（主役の顔の画面上の枠 x, y, w, h・ズーム1.0）を渡すと、主役の顔と同じ所で取れた顔だけ数える。"""
    faces = detect_faces(bg_out)
    if main_out is not None:
        faces = [f for f in faces if is_same_face(f, main_out)]
    n = masks.shape[0]
    res = []
    for i in range(n):
        z = zoom_at(i, n)
        tot = 0
        for f in faces:
            if f[3] < MIN_FACE_PX:
                continue
            zr = face_zone(f)
            r = tuple(c + (v - c) * z for v, c in zip(zr, (W / 2, H / 2, W / 2, H / 2)))
            c = _cells(r)
            if c:
                r0, r1, c0, c1 = c
                tot += int(masks[i, r0:r1, c0:c1].sum())
        res.append(tot)
    return res, faces


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("props")
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--focus-x", type=float)
    a = ap.parse_args()
    props = json.load(open(a.props, encoding="utf-8"))
    im = ImageOps.exif_transpose(Image.open(a.src)).convert("RGB")
    masks = dilate(text_masks(props))
    out, info = fit(im, masks.any(axis=0), focus_x=a.focus_x)
    if out is None:
        raise SystemExit(info)
    out.save(a.out, "JPEG", quality=90)
    ov = overlap_per_frame(masks, info["faces_src"], info["crop"])
    print(json.dumps({**info, "frames": len(ov), "overlap_frames": sum(1 for v in ov if v)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
