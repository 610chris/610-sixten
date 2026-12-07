#!/usr/bin/env python3
"""得点の型 V2 の完成 MP4 を、チェック表（journal_video/スコアリール_チェック表.md）の「作る係」の行で機械判定する。

    python3 journal_auto/score_v2_check.py <props.json> <完成.mp4> [--out result.json] [--no-render]

- 画像係（目で見る）の行は判定しない（"画像係" として空欄のまま返す）。合否は機械の行だけで出す。
- --no-render を付けない時は、効果音だけ・BGMだけ・文字だけの3本を追加で書き出して R17-c・R18・R11-b・R15-d を測る。
- 終了コード: 機械の行が全部 ✅ なら 0、1行でも ❌ なら 1（video_build.py はこれで写真版へ戻す）。
"""

import argparse, hashlib, json, os, re, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
VIDEO = os.path.join(os.path.dirname(HERE), "journal_video")
SRC = os.path.join(VIDEO, "src")
# チェック表「テンプレの基準値」（確定5本を書き出した時点）。ScoreVideoV2.tsx・timeline.ts はチェック表と同じ値。
# theme.ts だけは本番（origin/main ce4294ad9a）の版の値: チェック表の 196d98… は手元の古い作業ツリーの theme.ts で、
# 本番の theme.ts とは見出し・本文の幅計算とロゴの下地の値が違う（V2 が使う LABEL/SCORE/BRAND_TAG の位置・大きさは同じ）。
BASE_MD5 = {"ScoreVideoV2.tsx": "5708eeff5d17fa9b13fbdb393f53a0db",
            "timeline.ts": "7ddf620bb103f46c1f74b3b027a68cbf",
            "theme.ts": "a2f85bfb3cb0bfece059e49788059823"}
# 見本 p1 v16 の文字だけ書き出し（maker_v16.md）: 得点 y778-1003・ロゴ y1621-1688
REF_POINTS = (778, 1003)
# ロゴの枠: 下 12%・高さ 70px（theme.ts BRAND_TAG.bottomRatio・props heightPx）→ y1620〜1689。
# 見本の白ロゴ(1906x448・旧ロゴを白くした物)と本番の白ロゴ(2650x600・9/19 刷新の新ロゴ・上下に余白あり)は
# 画像が違うので、白の帯そのものでなく「枠の中に収まっているか」で比べる。
LOGO_BOX = (1920 - round(1920 * 0.12) - 70, 1920 - round(1920 * 0.12) - 1)
TOL = 6


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def grep(path, pat):
    return [l.rstrip("\n") for l in open(path, encoding="utf-8") if re.search(pat, l)]


def md5(path):
    return hashlib.md5(open(path, "rb").read()).hexdigest()


def ffprobe_v(path):
    r = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
             "stream=width,height,r_frame_rate,nb_read_frames", "-of", "json", path])
    return json.loads(r.stdout)["streams"][0]


def audio_codec(path):
    r = run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name",
             "-of", "csv=p=0", path])
    return r.stdout.strip()


def freeze(path):
    r = run(["ffmpeg", "-hide_banner", "-i", path, "-vf", "freezedetect=n=0.001:d=0.1", "-an", "-f", "null", "-"])
    return len(re.findall("freeze_start", r.stderr))


def same_frames(path):
    import numpy as np
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", path, "-vf",
                        "scale=270:480,format=gray", "-f", "rawvideo", "-"], capture_output=True)
    fr = np.frombuffer(r.stdout, np.uint8)
    n = fr.size // (270 * 480)
    fr = fr[: n * 270 * 480].reshape(n, 480, 270).astype(np.float32)
    d = np.abs(np.diff(fr, axis=0)).mean(axis=(1, 2))
    return int((d < 0.3).sum()), round(float(d.min()), 3)


def _gray_frames(path, a, b):
    import numpy as np
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{max(a, 0):.3f}", "-to", f"{b:.3f}",
                        "-i", path, "-vf", "scale=192:108,format=gray", "-f", "rawvideo", "-"], capture_output=True)
    fr = np.frombuffer(r.stdout, np.uint8)
    n = fr.size // (192 * 108)
    return fr[: n * 192 * 108].reshape(n, 108, 192).astype(np.float32)


def is_flash(path, t):
    """切れ目 t がカメラのフラッシュ（数コマだけ画面全体が明るくなり、同じ絵に戻る）か。
    1322 TikTok（0.5倍）で観客のフラッシュ 2か所を切れ目と拾った（maker_alt1322 §4）ため 2026-12-07 追加。
    条件: 切れ目の直前のコマより平均の明るさが 35 以上上がるコマがあり、0.25秒以内に明るさが直前±15 に戻り、
    戻ったコマと直前のコマの差（平均の絶対差）が 30 未満（同じカメラの続き）"""
    fr = _gray_frames(path, t - 0.20, t + 0.35)   # 明るくなる所・戻る所のどちらで拾われても入る幅
    if len(fr) < 4:
        return False
    m = fr.mean(axis=(1, 2))
    k0 = next((i for i in range(len(m)) if i + 1 < len(m) and m[i + 1] - m[i] >= 35), None)
    if k0 is None:
        return False
    for k in range(k0 + 2, len(m)):
        if abs(m[k] - m[k0]) <= 15:
            return float(abs(fr[k] - fr[k0]).mean()) < 30
    return False


def segments(path):
    dur = float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path]).stdout)
    r = run(["ffmpeg", "-hide_banner", "-i", path, "-vf", "scale=480:-2,select='gt(scene,0.12)',showinfo",
             "-an", "-f", "null", "-"])
    ts = [float(t) for t in re.findall(r"pts_time:([\d.]+)", r.stderr) if float(t) > 0.05]
    cuts = [0.0] + [t for t in ts if not is_flash(path, t)] + [dur]
    return [round(b - a, 3) for a, b in zip(cuts, cuts[1:]) if b - a > 0.05]


def render(props, out, codec, extra=()):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(props, f)
        pj = f.name
    r = run(["npx", "remotion", "render", "src/index.ts", "ScoreVideoV2", out, f"--props={pj}",
             f"--codec={codec}", "--log=error", *extra], cwd=VIDEO, timeout=1800)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-400:])


def still_last(props, out):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(props, f)
        pj = f.name
    frame = props["durationInFrames"] - 1
    r = run(["npx", "remotion", "still", "src/index.ts", "ScoreVideoV2", out, f"--props={pj}",
             f"--frame={frame}", "--log=error"], cwd=VIDEO, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-400:])


def bands(png):
    """白っぽい画素（>200）のある行の帯と左右端"""
    import numpy as np
    from PIL import Image
    a = np.asarray(Image.open(png).convert("L")).astype(np.int32)
    rows = (a > 200).any(axis=1)
    cols = np.where((a > 200).any(axis=0))[0]
    out, start = [], None
    for y, v in enumerate(rows):
        if v and start is None:
            start = y
        if not v and start is not None:
            out.append((start, y - 1))
            start = None
    if start is not None:
        out.append((start, len(rows) - 1))
    return out, (int(cols.min()), int(cols.max())) if cols.size else (None, None)


def vol(path, a, b):
    r = run(["ffmpeg", "-hide_banner", "-ss", str(a), "-to", str(b), "-i", path, "-af", "volumedetect",
             "-f", "null", "-"])
    m = re.search(r"max_volume: ([-\d.]+) dB", r.stderr)
    return float(m.group(1)) if m else None


def loud_spans(path, thr=-60.0, win=0.05):
    """50ms 窓で thr dBFS を超える区間（秒）"""
    import numpy as np
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", path, "-ac", "1", "-ar", "48000",
                        "-f", "f32le", "-"], capture_output=True)
    x = np.frombuffer(r.stdout, np.float32)
    n = int(48000 * win)
    spans = []
    for i in range(0, len(x) - n, n):
        pk = float(np.abs(x[i:i + n]).max())
        db = 20 * np.log10(pk) if pk > 0 else -200
        if db > thr:
            t = i / 48000
            if spans and abs(spans[-1][1] - t) < 1e-6:
                spans[-1][1] = t + win
            else:
                spans.append([t, t + win])
    return [[round(a, 2), round(b, 2)] for a, b in spans]


def check(props_path, mp4, do_render=True, work=None):
    props = json.load(open(props_path, encoding="utf-8"))
    work = work or tempfile.mkdtemp(prefix="score_v2_check_")
    os.makedirs(work, exist_ok=True)
    rows = {}

    def put(key, ok, val):
        rows[key] = {"ok": ok, "value": val}

    clip = os.path.join(VIDEO, "public", props["video"])
    # R5・R6（背景映像そのものと完成品の両方）
    fz_clip, fz_mp4 = freeze(clip), freeze(mp4)
    put("R5-a", fz_clip == 0 and fz_mp4 == 0, f"freezedetect 検出 clip {fz_clip}・完成品 {fz_mp4}")
    sc, dmin = same_frames(clip)
    put("R5-b", sc == 0, f"隣コマ差<0.3 のコマ {sc}（clip・最小差 {dmin}）")
    seg = segments(clip)
    put("R6", all(s >= 2.0 for s in seg), f"clip の場面長 {seg}秒（切れ目は scene>0.12。同じカットかの確認は画像係）")
    # R9
    src = props.get("_source") or {}
    game = props.get("_game") or {}
    put("R9-a", bool(src.get("title")) and bool(game.get("event")),
        f"素材「{src.get('title')}」／試合 ESPN {game.get('event')} {game.get('date_et')} {game.get('team')} vs {game.get('opponent')}"
        f"／props opponent {props.get('opponent')}（題の試合日・相手名で照合＝score_clip.py の検索条件）")
    put("R9-b", bool(src.get("channel")), f"{src.get('channel')} {src.get('url')}（score_clip.py の公式チャンネル名リストで限定）")
    used = [props.get("video"), props.get("bgm"), props.get("countTick"), (props.get("brandTag") or {}).get("src")]
    hs = "headshots" in json.dumps(props)
    put("R9-c", not hs, f"props に headshots {('あり' if hs else 'なし')}・使ったファイル {used}")
    # R10
    tl = os.path.join(SRC, "timeline.ts")
    txt = open(tl, encoding="utf-8").read()
    m = re.search(r"export const SCORE_IN = \{(.*?)\n\} as const;", txt, re.S)
    body = re.sub(r"\s+", " ", m.group(1)) if m else ""
    want = ["player: { start: 0.5", "underline: { start: 0.9", "opponent: { start: 1.1",
            "count: { start: 1.6, duration: 1.6", "pop: { duration: 0.35, scale: 1.08", "stats: { start: 3.6, stagger: 0.5"]
    lab = grep(tl, r"LABEL_IN = ")
    ok10 = all(w in body for w in want) and any("0.2" in l for l in lab)
    put("R10-a", ok10, f"SCORE_IN {body[:220]}／{lab}")
    bad = [k for k in props if re.search(r"(?i)start ?sec|delay|offset|scoreStart", k)]
    put("R10-b", not bad, f"秒の項目 {bad or 'なし'}")
    # R11
    th = os.path.join(SRC, "theme.ts")
    tr = grep(th, r"topRatio|bottomRatio")
    ttxt = open(th, encoding="utf-8").read()
    def ratio(block, key):
        mm = re.search(rf"export const {block} = \{{.*?{key}: ([\d.]+)", ttxt, re.S)
        return float(mm.group(1)) if mm else None
    vals = (ratio("LABEL", "topRatio"), ratio("SCORE", "topRatio"), ratio("BRAND_TAG", "bottomRatio"))
    put("R11-a", vals == (0.08, 0.24, 0.12), f"LABEL.topRatio {vals[0]}・SCORE.topRatio {vals[1]}・BRAND_TAG.bottomRatio {vals[2]}")
    # R13・R14・R15
    bt = props.get("brandTag") or {}
    put("R13-b", bt.get("src") == "assets/610journal-logo-white.png" and bt.get("heightPx") == 70, f"brandTag {bt}")
    v2 = os.path.join(SRC, "ScoreVideoV2.tsx")
    sa = grep(v2, r"^const SHADOW_A[12] = ")
    put("R14-a", sa == ["const SHADOW_A1 = 0.35;", "const SHADOW_A2 = 0.2;"], sa)
    t = grep(v2, r"^const TEXT_SCALE = ")
    put("R15-a", t == ["const TEXT_SCALE = 1.25;"], t)
    s = grep(v2, r"^const STAT_SCALE = ")
    put("R15-b", s == ["const STAT_SCALE = 1.5;"], s)
    lh = grep(v2, r"statLineHeight = ")
    put("R15-c", any("lines.length >= 5 ? 1.4 : SCORE.stats.lineHeight" in l for l in lh), [l.strip() for l in lh])
    # R16
    put("R16-a", True, "背景＝プレー映像（template score2・props.video）")
    put("R16-b", True, "対象外（プレー映像）")
    # R17
    put("R17-a", "countHit" not in props, f"countHit {'あり' if 'countHit' in props else 'なし'}")
    put("R17-b", props.get("countTick") == "audio/count_tick_v13c.wav", props.get("countTick"))
    # R19・R20
    pv = ffprobe_v(mp4)
    cv = ffprobe_v(clip)
    nb, cnb = int(pv["nb_read_frames"]), int(cv["nb_read_frames"])
    put("R19-a", props["durationInFrames"] == nb == cnb, f"durationInFrames {props['durationInFrames']}・完成品 {nb}・clip {cnb}")
    md = {n: md5(os.path.join(SRC, n)) for n in BASE_MD5}
    ok19 = all(md[n] == BASE_MD5[n] for n in BASE_MD5)
    put("R19-b", ok19, {n: ("一致" if md[n] == BASE_MD5[n] else f"不一致 {md[n]}") for n in md})
    put("R20-a", (pv["width"], pv["height"], pv["r_frame_rate"]) == (1080, 1920, "30/1"),
        f"{pv['width']}x{pv['height']} {pv['r_frame_rate']}")
    ac = audio_codec(mp4)
    put("R20-b", ac == "aac" and props.get("bgm") == "audio/kings_rising.mp3", f"音声 {ac or 'なし'}・bgm {props.get('bgm')}")

    if do_render:
        base = {k: v for k, v in props.items() if not k.startswith("_")}
        sfx = os.path.join(work, "sfx.wav")
        bgm = os.path.join(work, "bgm.wav")
        render(dict(base, bgm=None), sfx, "wav")
        render(dict(base, countTick=None), bgm, "wav")
        spans = loud_spans(sfx)
        inside = all(1.6 - 0.05 <= a and b <= 3.2 + 0.05 for a, b in spans) and bool(spans)
        put("R17-c", inside, f"効果音だけで −60dBFS を超える区間 {spans[:3]}…{spans[-1:] if spans else ''}（{len(spans)}区間）")
        vs, vb = vol(sfx, 1.6, 3.2), vol(bgm, 1.6, 3.2)
        diff = round(vs - vb, 1) if vs is not None and vb is not None else None
        put("R18", diff is not None and -12.0 <= diff <= -10.0, f"1.6〜3.2秒 max: 効果音 {vs}dB・BGM {vb}dB・差 {diff}dB")
        png = os.path.join(work, "overlay_last.png")
        still_last(dict(base, overlayOnly=True), png)
        bs, (xl, xr) = bands(png)
        logo = [b for b in bs if b[0] >= 1600]
        non_logo_bottom = max([b[1] for b in bs if b[0] < 1600], default=None)
        pts = [b for b in bs if abs(b[0] - REF_POINTS[0]) <= TOL and abs(b[1] - REF_POINTS[1]) <= TOL]
        ok_logo = bool(logo) and logo[0][0] >= LOGO_BOX[0] - 1 and logo[-1][1] <= LOGO_BOX[1] + 1
        put("R11-b", bool(pts) and ok_logo,
            f"文字だけ最後のコマの白の帯 {bs}／得点帯 {pts or 'なし'}（見本 {REF_POINTS}）／ロゴ帯 {logo}（枠 {LOGO_BOX}・見本の旧ロゴは 1621-1688）")
        ok15d = non_logo_bottom is not None and non_logo_bottom < 1580 and xl is not None and xl > 0 and xr < 1079
        put("R15-d", ok15d, f"ロゴ以外の最下端 y{non_logo_bottom}・左右端 x{xl}〜{xr}（重なりは帯が分かれていることで確認）")
    for k in ("R1-a", "R1-b", "R2", "R3", "R4", "R7", "R8", "R9-d", "R10-c", "R12", "R13-a", "R14-b"):
        rows[k] = {"ok": None, "value": "画像係（機械では判定しない）"}
    mech = [k for k, v in rows.items() if v["ok"] is not None]
    passed = all(rows[k]["ok"] for k in mech)
    return {"pass": passed, "rows": rows, "work": work}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("props")
    ap.add_argument("mp4")
    ap.add_argument("--out")
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--work")
    a = ap.parse_args()
    res = check(a.props, a.mp4, not a.no_render, a.work)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
    for k, v in res["rows"].items():
        mark = "✅" if v["ok"] else ("❌" if v["ok"] is False else "—")
        print(f"{mark} {k}: {v['value']}")
    print("合格" if res["pass"] else "不合格")
    sys.exit(0 if res["pass"] else 1)


if __name__ == "__main__":
    main()
