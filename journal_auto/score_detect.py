#!/usr/bin/env python3
"""score_detect.py — スコアリール全自動（試合映像版）の判定モデル（2026-12-07 #38）

score_clip.py の judge_shot から呼ぶ。機械で判定できなかった条件を、公開モデルで判定する。
  - リング通過（R7）: OWLv2（google/owlv2-base-patch16-ensemble・文字で物を指定して探す公開モデル）で
    各コマの「リング＋ネット」と「ボール」を探し、ボールがリングの上 → リングの中/下（リングの横幅の内側）へ
    動いた瞬間を「通過」とする。通過が縦切り出しの枠の中で起きたものだけ数える。
  - プレーの終わり（R2・R3）: 使う場面は「場面の中で通過が起き、通過の END_MIN 秒以上あとに場面が続く」ものだけ。
    場面の終わりは min(元の切れ目の手前, 通過 + END_AFTER 秒) にする（決まった後で切る）。
    つなぎ目も同じ（全場面がそれぞれ決まってから切れる＝決まる前で切れた場面を置かない）。
  - アングル（R1）: open_clip ViT-L-14（laion2b）で、縦切り出しの枠を 0.5秒おきに「下から/床/ゴール下/寄りのスロー」
    4文と「上からの引きの中継/真上」3文に当て、真上・引き側の確率の平均で決める。
    ANGLE_NG 以上 → ❌、ANGLE_OK 以下 → ✅、間 → 判定不可（=満たさない）。
  - 中継スコアバー: score_clip.py の OCR（0.5秒おき）を使う。誤検出対策で「時計 11:23 形式は1回で ❌、
    OT/1ST/4.5 など短い手がかりだけは2回以上で ❌」に変えた（score_clip.scorebar_verdict）。

使う物: torch・transformers・open_clip_torch（pip。有料API・認証なし。重みは初回に Hugging Face から自動で取る）。
動かない環境（パッケージが無い）では available()=False を返し、score_clip 側は全部「判定不可＝満たさない」になる。
"""
import os

OWL_ID = "google/owlv2-base-patch16-ensemble"
CLIP_ARCH, CLIP_PRE = "ViT-L-14", "laion2b_s32b_b82k"
STEP = float(os.environ.get("SCORE_DETECT_STEP", "0.1"))   # リング通過を見るコマの間隔（秒・元動画の時間）
HOOP_MIN = 0.20     # OWLv2 のリングの確信度の下限
BALL_MIN = 0.15     # OWLv2 のボールの確信度の下限
END_MIN = 0.40      # 通過から場面の終わりまで最低これだけ続くこと（決まった直後で切れていない）
END_AFTER = 1.20    # 通過からこれだけ後で切る（見本: p2 0.43秒・p4 約1秒・ウェンバンヤマ 1.4秒）
END_MAX = 2.50      # 場面を2秒にするために延ばすのはここまで（次のプレーに入らないため）
# 「最後の通過」をのばす条件（#1295fix・2026-12-09）: 1295 Shorts OUjAy1N8bKk で、決まった後に選手が持つボール
# （リングの箱の上端から箱の高さの 2.8〜4 倍下）や網の一部の誤検出（横に 0.5 リング幅ずれる）も「通過」と数え、
# 直前の通過から 1.5秒以内なら同じシュートとしてつないだため、last=True の「最後の通過」が 5.2→8.7秒まで鎖のように
# のび、クリッパーズのインバウンドの途中まで入った（check_visual_1295_auto）。最初の通過の数え方は変えない（eval_v5・
# 正解側にも「下」がリングの 3.6〜10 倍下の通過がある: p2 ダンク・1295 s18）。のばすのは次を全部満たす通過だけ:
LAST_SPAN = 1.5        # そのシュートの最初の通過からこの秒数まで（見本: 1322 tt 1.30秒・1322 s16 1.20・p4 S2 1.10）
LAST_BELOW_MAX = 1.5   # 「下」のボールがリングの箱の上端から箱の高さのこの倍まで（網の中〜すぐ下。見本 0.61〜0.76）
LAST_DX = 0.3          # 「上」→「下」のボールの横ずれがリングの横幅のこの割合まで（見本 0.01〜0.03・1295 誤検出 0.56）
ANGLE_NG = 0.50    # eval_v2（正解20場面）: 引き/真上の正解は 0.514・0.75・0.91、よいアングルは最大 0.456
ANGLE_OK = 0.47    # 0.47〜0.50 は判定不可（＝使わない）。境目が近いので場面が増えたら測り直す
# 決まる瞬間のアングル（#36d-1・2026-12-07）: 場面全体の平均だけだと、寄り/背中のコマが多い場面で
# 「上からの引きの中継で決まる」場面を通してしまった（1295 s7・s18、check_visual_scorebar_1295 R1）。
# 枠の中の最後の通過の PASS_PRE 秒前〜PASS_POST 秒後を PASS_STEP 秒おきに測る（out/detect/pass_window_exp.json）。
#   ① 決まる瞬間の平均 ≥ ANGLE_PASS_NG → ❌（eval_v5 23場面: 正解側の最大 0.444 wemby seg1／引きの 1295 s7 0.546・s18 0.553・1322 s17 0.805。
#      アングル 23/23・通過 17/17）
#   ② 決まる瞬間の平均 ≥ WIDE_PASS_NG かつ 通過時のリングの横幅が枠の高さの WIDE_HOOP_W 未満 → ❌（遠くの引きの中継）
#      （1295 s7 0.068・s18 0.072。正解側でリングが小さいのは wemby seg3 0.077 だけで、その CLIP は 0.02）
PASS_PRE, PASS_POST, PASS_STEP = 0.25, 0.75, 0.25
ANGLE_PASS_NG = float(os.environ.get("SCORE_ANGLE_PASS_NG", "0.50"))
WIDE_PASS_NG, WIDE_HOOP_W = 0.35, 0.10

POS = ["a low angle photo looking up at a basketball player at the hoop",
       "a courtside floor-level photo of basketball players",
       "a photo from under the basketball hoop looking up at the backboard",
       "a slow motion close-up of a basketball player"]
NEG = ["a wide broadcast camera view of a basketball court from high in the stands",
       "a bird's-eye view from a camera above the basket looking straight down at the floor and players",
       "a top-down view of the basketball rim from above, with the court floor below it"]

_m = {}


def available():
    try:
        import torch, transformers, open_clip  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _dev():
    import torch
    return "mps" if torch.backends.mps.is_available() else ("cuda" if torch.cuda.is_available() else "cpu")


def _owl():
    if "owl" not in _m:
        from transformers import Owlv2Processor, Owlv2ForObjectDetection
        _m["owlp"] = Owlv2Processor.from_pretrained(OWL_ID)
        _m["owl"] = Owlv2ForObjectDetection.from_pretrained(OWL_ID).to(_dev()).eval()
    return _m["owlp"], _m["owl"]


def _clip():
    if "clip" not in _m:
        import open_clip, torch
        model, _, pre = open_clip.create_model_and_transforms(CLIP_ARCH, pretrained=CLIP_PRE)
        model = model.to(_dev()).eval()
        tok = open_clip.get_tokenizer(CLIP_ARCH)
        with torch.no_grad():
            tf = model.encode_text(tok(POS + NEG).to(_dev()))
            tf /= tf.norm(dim=-1, keepdim=True)
        _m["clip"], _m["pre"], _m["tf"] = model, pre, tf
    return _m["clip"], _m["pre"], _m["tf"]


def _frames(path, a, b, step):
    import cv2
    cap = cv2.VideoCapture(path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    cap.set(cv2.CAP_PROP_POS_MSEC, a * 1000)
    t_next = a
    while True:
        t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
        ok, fr = cap.read()
        if not ok or t > b:
            break
        if t + 0.5 / fps >= t_next:
            yield t, fr
            t_next += step
    cap.release()


def crop_box(src_w, src_h, cx):
    cw = round(src_h * 9 / 16 / 2) * 2
    x = int(round(min(max(cx - cw / 2, 0), src_w - cw)))
    return x, cw


# ---------------- リング・ボールの検出 ----------------
def track(path, a, b, step=STEP, batch=8):
    """[{t, hoop:(x1,y1,x2,y2,score)|None, balls:[(x1,y1,x2,y2,score),...]}]（元動画の座標）"""
    import cv2, torch
    from PIL import Image
    proc, owl = _owl()
    q = ["a basketball hoop rim with net", "a basketball"]
    out, buf = [], []

    def flush():
        ims = [Image.fromarray(cv2.cvtColor(f, cv2.COLOR_BGR2RGB)) for _, f in buf]
        with torch.no_grad():
            inp = proc(text=[q] * len(ims), images=ims, return_tensors="pt").to(_dev())
            res = owl(**inp)
        sizes = torch.tensor([[max(im.size)] * 2 for im in ims])
        dets = proc.post_process_grounded_object_detection(res, threshold=min(HOOP_MIN, BALL_MIN),
                                                           target_sizes=sizes)
        for (t, f), d in zip(buf, dets):
            hoop, balls = None, []
            for s, l, bx in zip(d["scores"].tolist(), d["labels"].tolist(), d["boxes"].tolist()):
                box = (*[float(v) for v in bx], round(s, 3))
                if l == 0 and s >= HOOP_MIN and (hoop is None or s > hoop[4]):
                    hoop = box
                elif l == 1 and s >= BALL_MIN:
                    balls.append(box)
            out.append({"t": round(t, 3), "hoop": hoop, "balls": balls})
        buf.clear()

    for t, f in _frames(path, a, b, step):
        buf.append((t, f))
        if len(buf) >= batch:
            flush()
    if buf:
        flush()
    return out


def _smooth_hoop(tr, i, win=3):
    """前後 win コマのリングの箱の中央値（1コマだけの見落とし・ぶれを埋める）"""
    import numpy as np
    hs = [tr[k]["hoop"] for k in range(max(0, i - win), min(len(tr), i + win + 1)) if tr[k]["hoop"]]
    if not hs:
        return None
    return tuple(float(np.median([h[j] for h in hs])) for j in range(4))


def ring_passes(tr, crop=None, last=False):
    """ボールがリングの上 → リングの中/下（横幅の内側）へ動いた時刻のリスト。
    crop=(x, cw) を渡すと、その縦の枠の中でリングが見えている通過だけを返す（R7「画面に見える」）。
    1.5秒以内に続く通過は同じシュートとして1回に数える。last=True なら各シュートの最後の通過の時刻を返す
    （スローの中でリングの上で一度沈んでから決まる場面＝1322 TikTok で、最初の時刻だと決まる前で切れたため）。
    「最後の通過」をのばすのは LAST_SPAN・LAST_BELOW_MAX・LAST_DX を満たす通過だけ（#1295fix）"""
    above = None   # 直前に「リングの上」にいた時刻
    passes, lasts = [], []
    chain = None   # 同じシュートとしてつなぐ判定に使う直前の通過（元の lasts[-1] と同じ）
    for i, fr in enumerate(tr):
        h = _smooth_hoop(tr, i)
        if h is None or not fr["balls"]:
            continue
        x1, y1, x2, y2 = h
        hw, hh, hcx = x2 - x1, y2 - y1, (x1 + x2) / 2
        if crop and not (crop[0] <= hcx <= crop[0] + crop[1]):
            continue
        for b in sorted(fr["balls"], key=lambda b: -b[4]):
            bw = b[2] - b[0]
            bcx, bcy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            if not (0.15 * hw <= bw <= 1.1 * hw):   # リングと同じ奥行きにあるボールだけ
                continue
            if bcy < y1 + 0.20 * hh and abs(bcx - hcx) < 1.0 * hw:
                above, above_x = fr["t"], bcx
                break
            if above is not None and bcy > y1 + 0.45 * hh and abs(bcx - hcx) < 0.45 * hw \
                    and fr["t"] - above <= 3.0:
                t = fr["t"]
                if not passes or t - chain > 1.5:   # 同じシュートの続き（ネットの中→下）は1回（数え方は元のまま）
                    passes.append(t)
                    lasts.append(t)
                elif t - passes[-1] <= LAST_SPAN and bcy <= y1 + LAST_BELOW_MAX * hh \
                        and abs(bcx - above_x) <= LAST_DX * hw:
                    lasts[-1] = t
                chain = t
                above = None
                break
    return lasts if last else passes


def hoop_size_at(tr, t, crop_h):
    """時刻 t（通過）のリングの横幅（前後のコマの中央値）を、切り出す枠の高さに対する割合で返す。
    上からの引きの中継はリングが小さく映る（1295 s18: CLIP では見分けられなかった）"""
    if t is None or not tr:
        return None
    k = min(range(len(tr)), key=lambda i: abs(tr[i]["t"] - t))
    h = _smooth_hoop(tr, k)
    return round((h[2] - h[0]) / crop_h, 4) if h else None


def hoop_seen(tr):
    return sum(1 for f in tr if f["hoop"]) / max(len(tr), 1)


# ---------------- アングル ----------------
def clip_ng(fr):
    """1コマ（切り出し済み）の 真上・引き側の確率"""
    import cv2, torch
    from PIL import Image
    model, pre, tf = _clip()
    im = pre(Image.fromarray(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB))).unsqueeze(0).to(_dev())
    with torch.no_grad():
        f = model.encode_image(im)
        f /= f.norm(dim=-1, keepdim=True)
        p = (100 * f @ tf.T).softmax(-1)[0].cpu().tolist()
    return round(sum(p[len(POS):]), 3)


def _cut(fr, cx=None, win=None):
    if win is not None:
        x, y, w, h = win
        return fr[y:y + h, x:x + w]
    h, w = fr.shape[:2]
    if w > h:
        x, cw = crop_box(w, h, cx)
        return fr[:, x:x + cw]
    return fr


def angle_ng(path, a, b, cx, step=0.5, win=None):
    """縦の枠（cx 中心・または win=(x,y,w,h)）を step 秒おきに CLIP に当て、真上・引き側の確率の平均と各コマの値を返す"""
    vals = [clip_ng(_cut(fr, cx, win)) for t, fr in _frames(path, a, b, step)]
    m = sum(vals) / len(vals) if vals else None
    return (round(m, 3) if m is not None else None), vals


def angle_at_pass(path, passes, a, b, cx=None, win=None):
    """決まる瞬間（枠の中の最後の通過）の前後のアングル。通過が無ければ (None, [])"""
    if not passes:
        return None, []
    t = passes[-1]
    return angle_ng(path, max(a, t - PASS_PRE), min(b, t + PASS_POST), cx, PASS_STEP, win)


def angle_verdict(ng, pass_ng=None, hoop_w=None):
    if ng is None:
        return None
    if ng >= ANGLE_NG or (pass_ng is not None and pass_ng >= ANGLE_PASS_NG):
        return False
    if pass_ng is not None and hoop_w is not None and pass_ng >= WIDE_PASS_NG and hoop_w < WIDE_HOOP_W:
        return False
    if ng <= ANGLE_OK:
        return True
    return None


def end_point(inp, a, b, min_len=2.0):
    """切る所。最後の通過の END_AFTER 秒後（2秒に足りない時は2秒まで延ばす。ただし通過の END_MAX 秒後まで）、
    元の切れ目の手前 b を超えない。通過のあと END_MIN 秒以上続かない場面は「決まった直後で切れる」＝❌"""
    if not inp:
        return {"end_at": None, "ends_after_play": None}
    last = inp[-1]
    end = min(b, max(last + END_AFTER, min(a + min_len + 0.05, last + END_MAX)))
    return {"end_at": round(end, 3), "ends_after_play": (end - last) >= END_MIN}


# ---------------- 1場面の判定（score_clip.judge_shot から） ----------------
def judge(path, a, b, cx, src_w, src_h):
    """a〜b（元動画の秒・TRIM 済み）の場面について、アングル・リング通過・プレーの終わりを判定する。
    戻り値: dict(angle_ng, angle_frames, angle, passes, pass_in_crop, hoop_seen, score, end_at, ends_after_play)"""
    tr = track(path, a, b)
    allp = ring_passes(tr)
    x, cw = crop_box(src_w, src_h, cx)
    inp = ring_passes(tr, (x, cw))
    if allp and not inp:   # 通過が縦の枠の外 → 最後の通過の時のリングを枠の真ん中に寄せて測り直す
        k = min(range(len(tr)), key=lambda i: abs(tr[i]["t"] - allp[-1]))
        h = _smooth_hoop(tr, k)
        if h:
            cx = (h[0] + h[2]) / 2
            x, cw = crop_box(src_w, src_h, cx)
            inp = ring_passes(tr, (x, cw))
    seen = hoop_seen(tr)
    r = {"passes": allp, "pass_in_crop": inp, "hoop_seen": round(seen, 2), "crop_x": x, "crop_cx": round(cx, 1),
         "hoop_w_pass": hoop_size_at(tr, inp[-1] if inp else None, src_h)}
    if inp:
        r["score"] = True
    elif allp:
        r["score"] = None        # 通過はあるが縦の枠の外（枠を動かせば入るかもしれない）
    elif seen >= 0.3:
        r["score"] = False       # リングは見えているのに通過なし
    else:
        r["score"] = None        # リングがほとんど見えない＝判定不可
    if inp:   # 記録だけ。中継ハイライトの切る所は最初の通過で決める（最後の通過にすると p4 S2 が 7.43秒＝正解 5.9〜7.1 の外になった・eval_v4）
        r["pass_last_in_crop"] = [t for t in ring_passes(tr, (x, cw), last=True)]
    r.update(end_point(inp, a, b))
    # アングルは実際に使う区間（頭〜決まった後で切る所）で測る
    ng, vals = angle_ng(path, a, r["end_at"] or b, cx)
    png, pvals = angle_at_pass(path, inp, a, b, cx)
    r.update({"angle_ng": ng, "angle_frames": vals, "angle_pass_ng": png, "angle_pass_frames": pvals,
              "angle": angle_verdict(ng, png, r["hoop_w_pass"])})
    return r


if __name__ == "__main__":  # 単体の確認: python score_detect.py 動画 開始秒 終了秒 [cx]
    import json, sys, cv2
    p, a, b = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
    cap = cv2.VideoCapture(p)
    w, h = int(cap.get(3)), int(cap.get(4))
    cx = float(sys.argv[4]) if len(sys.argv) > 4 else w / 2
    print(json.dumps(judge(p, a, b, cx, w, h), ensure_ascii=False))
