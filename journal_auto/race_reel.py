"""推移リール（ランキングのバーチャートレース）の毎朝の指揮。.github/workflows/race-reel.yml が呼ぶ。

  0. 今日が作る日か: race_config.json の interval_days（3日）。前に作った日（JST）からその日数たっていなければ
     何もしない（ESPN も叩かない・Release にも書かない）。作る日はテーマを rotation の順に選ぶ
     （今の一巡でまだ作っていない最初のテーマ・enabled=false は飛ばす・全部作ったら一巡リセット）。
     同じテーマが max_theme_failures 回続けて作れなければ（写真が無い等）そのテーマを今の一巡では飛ばす。
     状態は race_status.json の theme_cycle（{done, last_built_date, last_theme, fail}）。
  1. 状態を Release「race-reels」から取る（race_status.json / race_gamelog.json / race_names_ja.json / race_rookies.json）
  2. race_data.py: ESPN から直近の試合を取り直して、そのテーマで集計 → journal_video/src/race-data-v2.json, race-meta.json
  3. scripts/race_cuts.ts: この動画で1位になる選手 → race_photos.py: 写真ライブラリから背景写真
     工程41: 写真が無くても止めない（最初の1位が無理なら次に1位になる選手の写真で始める・誰も無ければ写真なしの黒背景）
  4. scripts/render_race.ts: 書き出し（BGM＋効果音。音声が無ければ失敗にする）
  5. Release に race-<テーマ>-<日付>.mp4 と race-<テーマ>-latest.mp4 を置く・status を更新
  6. 投稿は RACE_POST（GitHub のリポジトリ変数・on/off・未設定=off）が on の時。post_frequency=each_build（既定）は
     作った日ごと（=3日に1本）・weekly は post_weekday の日だけ・daily は毎回（または workflow_dispatch の post=true）。
     同じテーマ×データ日付で二重に出さない・1日1本・失敗3回で止める

手元で試す: python3 journal_auto/race_reel.py --local --state-dir <dir> [--out <mp4>] [--theme 3pm] [--force true]
  --theme は順番を無視してそのテーマで作る（作る日かの判定も飛ばす）。--force true は作る日かの判定を飛ばす。
  --local は Release・IG に一切触らない（gh を呼ばない・投稿しない）。投稿するかの判定だけ表示する。
状態は commit しない（video_build.py と同じ方針: commit すると push で他の workflow が空振りで起動する）。
"""
import argparse, json, os, re, shutil, subprocess, sys, tempfile
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import race_data  # noqa: E402

ROOT = os.path.dirname(HERE)
VIDEO = os.path.join(ROOT, "journal_video")
CONFIG = os.path.join(HERE, "race_config.json")
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "race-reel.yml")
BGM = os.path.join(VIDEO, "public", "audio", "bgm_race.mp3")
TICK = os.path.join(VIDEO, "public", "audio", "race_tick.wav")
JST = timezone(timedelta(hours=9))
TAG = "race-reels"
REPO_URL = "https://github.com/610chris/610-sixten/releases/download"
STATE_FILES = ("race_status.json", "race_gamelog.json", "race_names_ja.json", "race_rookies.json")
MAX_ATTEMPTS = 3
WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def gh(*args, check=True):
    return subprocess.run(["gh", *args], check=check, capture_output=True, text=True)


def load_config():
    cfg = json.load(open(CONFIG, encoding="utf-8"))
    assert cfg["post_frequency"] in ("each_build", "weekly", "daily"), cfg["post_frequency"]
    assert cfg["post_weekday"] in WEEKDAYS, cfg["post_weekday"]
    assert int(cfg["interval_days"]) >= 1, cfg["interval_days"]
    for t in cfg["rotation"]:
        assert t in cfg["themes"], f"rotation の {t} が themes に無い"
    assert any(cfg["themes"][t].get("enabled") for t in cfg["rotation"]), "rotation に enabled のテーマが無い"
    # cron（UTC）と build_time_jst の食い違いを止める
    if os.path.exists(WORKFLOW):
        m = re.search(r"cron:\s*'(\d+) (\d+) \* \* \*'", open(WORKFLOW, encoding="utf-8").read())
        if m:
            h, mi = (int(m[2]) + 9) % 24, int(m[1])
            if f"{h:02d}:{mi:02d}" != cfg["build_time_jst"]:
                raise SystemExit(f"race_config.json の build_time_jst {cfg['build_time_jst']} と race-reel.yml の cron "
                                 f"（JST {h:02d}:{mi:02d}）が違う。両方を同じ時刻にする")
    return cfg


def make_day(cfg, cyc, today):
    """→ (今日作るか, 理由)。前に作った日（JST の日付）から interval_days 日たっていれば作る"""
    last = cyc.get("last_built_date")
    if not last:
        return True, "まだ1本も作っていない"
    gap = (today - datetime.fromisoformat(last).date()).days
    if gap >= int(cfg["interval_days"]):
        return True, f"前に作った日（{last}）から{gap}日"
    return False, f"前に作った日（{last}）から{gap}日（{cfg['interval_days']}日ごと）"


def next_theme(cfg, cyc):
    """今の一巡でまだ作っていない最初のテーマ。全部済みなら一巡リセット（cyc['done'] を空にして先頭から）"""
    on = [t for t in cfg["rotation"] if cfg["themes"][t].get("enabled")]
    left = [t for t in on if t not in cyc.get("done", [])]
    if not left:
        cyc["done"] = []
        left = on
    return left[0]


def theme_failed(cfg, cyc, theme):
    """作れなかった（写真が無い等）。同じテーマが max_theme_failures 回続いたら今の一巡では飛ばす"""
    f = cyc.setdefault("fail", {})
    f[theme] = f.get(theme, 0) + 1
    if f[theme] >= int(cfg.get("max_theme_failures", 3)):
        cyc.setdefault("done", []).append(theme)
        cyc.setdefault("skipped", []).append(theme)
        f.pop(theme)
        return f"{cfg['max_theme_failures']}回続けて作れなかったので今の一巡では飛ばす"
    return f"失敗 {f[theme]}回目（次の朝も同じテーマで作り直す）"


def switch_on(env_value):
    v = (env_value or "").strip().lower()
    return v in ("on", "true", "1", "yes")


def post_decision(cfg, status, data_through, now, force_post, switch):
    """→ (投稿する?, 理由)"""
    if not (switch or force_post):
        return False, "RACE_POST が off（未設定）"
    if not force_post and cfg["post_frequency"] == "weekly" and WEEKDAYS[now.weekday()] != cfg["post_weekday"]:
        return False, f"週1（{cfg['post_weekday']}）の日ではない"
    if status.get("posted_data_through") == data_through:
        return False, f"このテーマ×データ日付（{data_through}）は投稿済み"
    if (status.get("reel_posted_at") or "")[:10] == now.date().isoformat():
        return False, "今日はもう1本出した"
    if status.get("reel_attempts", 0) >= MAX_ATTEMPTS and status.get("attempt_data_through") == data_through:
        return False, f"投稿失敗が{MAX_ATTEMPTS}回続いた（{status.get('reel_error', '')[:80]}）"
    return True, "投稿する"


def summary(lines):
    p = os.environ.get("GITHUB_STEP_SUMMARY")
    text = "\n".join(lines)
    log(text)
    if p:
        with open(p, "a", encoding="utf-8") as f:
            f.write(text + "\n")


def has_audio(mp4):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_name",
                          "-of", "csv=p=0", mp4], capture_output=True, text=True).stdout.strip()
    dur = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", mp4],
                         capture_output=True, text=True).stdout.strip()
    return bool(out), float(dur or 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--local", action="store_true", help="Release・IG に触らない（手元の試し）")
    ap.add_argument("--state-dir", help="状態の置き場（--local の時は必須）")
    ap.add_argument("--out", help="書き出し先 mp4（既定 journal_video/out/race-pts.mp4）")
    ap.add_argument("--post", default="false", help="true でスイッチに関係なくこの実行で投稿（workflow_dispatch 用）")
    ap.add_argument("--force", default="false", help="true で作る日でなくても作る")
    ap.add_argument("--theme", default="", help="このテーマで作る（順番と作る日の判定を無視・手元の試しと workflow_dispatch 用）")
    a = ap.parse_args()
    force = a.force == "true"
    force_post = a.post == "true" and not a.local
    cfg = load_config()
    remote = not a.local
    if a.local and not a.state_dir:
        raise SystemExit("--local には --state-dir が要る")
    state = os.path.abspath(a.state_dir or tempfile.mkdtemp(prefix="race_state_"))  # tsx は cwd=journal_video で動くので絶対パスに
    os.makedirs(state, exist_ok=True)
    for f in (BGM, TICK):
        if not os.path.exists(f):
            raise SystemExit(f"音が無いので書き出さない（BGMなしの動画は作らない）: {f}")

    if remote:
        if gh("release", "view", TAG, check=False).returncode != 0:
            gh("release", "create", TAG, "--title", "610 推移リール（ランキング推移）",
               "--notes", "journal_auto/race_reel.py が3日ごとに置く推移型リール（1080x1920・テーマは順番に替わる）と状態ファイル。")
        for fn in STATE_FILES:
            gh("release", "download", TAG, "-p", fn, "-D", state, "--clobber", check=False)
    sp = os.path.join(state, "race_status.json")
    status = json.load(open(sp)) if os.path.exists(sp) else {}
    now = datetime.now(JST)
    cyc = status.setdefault("theme_cycle", {"done": [], "last_built_date": None, "last_theme": None, "fail": {}})
    if a.theme:
        if a.theme not in cfg["themes"]:
            raise SystemExit(f"--theme {a.theme} が race_config.json の themes に無い")
        theme, why_day = a.theme, f"--theme {a.theme} の指定"
    else:
        go_day, why_day = make_day(cfg, cyc, now.date())
        if not go_day and not force:
            # 出さない日は何も作らない（ESPN も Release も触らない）
            summary(["## 推移リール", f"- 今日は作らない: {why_day}"])
            return 0
        theme = next_theme(cfg, cyc)
    tcfg = cfg["themes"][theme]
    log(f"テーマ {theme}（{tcfg['title']}）・{why_day}")

    def save_state(upload=remote):
        json.dump(status, open(sp, "w"), ensure_ascii=False, indent=1)
        if upload:
            for fn in STATE_FILES:
                if os.path.exists(os.path.join(state, fn)):
                    gh("release", "upload", TAG, os.path.join(state, fn), "--clobber")

    meta = race_data.build(state, theme, force=True)
    if meta is None:
        status["last_run"] = {"at": now.isoformat(timespec="seconds"), "result": "skipped_no_games", "theme": theme}
        save_state()
        summary(["## 推移リール", "- レギュラーシーズンの試合がまだ無いので作らない"])
        return 0
    through = meta["data_through"]
    key = f"{theme}:{through}"  # 同じテーマ×同じデータ日付は作り直さない（テーマが違えば同じデータ日付でも作る）
    if status.get("built_key") == key and not force:
        status["last_run"] = {"at": now.isoformat(timespec="seconds"), "result": "skipped_same_theme_and_day"}
        save_state()
        summary(["## 推移リール", f"- {theme} は最終日 {through} で作り済み"])
        return 0

    cuts_json = os.path.join(state, "race_cuts.json")
    subprocess.run(["npx", "tsx", "scripts/race_cuts.ts", cuts_json], cwd=VIDEO, check=True, stdin=subprocess.DEVNULL)
    cuts = json.load(open(cuts_json))["cuts"]
    import race_photos  # cv2 を使うので必要になってから読む
    used = {}
    for h in status.get("photo_history", [])[-20:]:
        used[h] = used.get(h, 0) + 1
    photos, record = race_photos.build(cuts, used)
    if photos is None:  # 工程41から build は None を返さない（念のため残す）
        what = theme_failed(cfg, cyc, theme) if not a.theme else "（--theme 指定なので順番の状態は変えない）"
        status["last_run"] = {"at": now.isoformat(timespec="seconds"), "result": "no_photo", "theme": theme, "photos": record}
        save_state()
        summary(["## 推移リール", f"- {theme}: 最初の1位（{cuts[0]['en']}）の写真が写真ライブラリから取れないので作らない・{what}"])
        return 1

    out = os.path.abspath(a.out or os.path.join(VIDEO, "out", f"race-{theme}.mp4"))
    t0 = datetime.now()
    subprocess.run(["npx", "tsx", "scripts/render_race.ts", out], cwd=VIDEO, check=True, stdin=subprocess.DEVNULL)
    render_sec = (datetime.now() - t0).total_seconds()
    audio, dur = has_audio(out)
    if not audio or not (29.5 < dur < 30.5):
        raise SystemExit(f"書き出しの検算NG: 音声={audio} 長さ={dur}")

    url = None
    if remote:
        tmp = tempfile.mkdtemp()
        dated = os.path.join(tmp, f"race-{theme}-{through.replace('-', '')}.mp4")
        latest = os.path.join(tmp, f"race-{theme}-latest.mp4")
        shutil.copy(out, dated)
        shutil.copy(out, latest)
        gh("release", "upload", TAG, dated, latest, "--clobber")
        url = f"{REPO_URL}/{TAG}/{os.path.basename(dated)}"

    credits = [p["credit"] for p in photos.values() if p.get("credit")]
    data = json.load(open(os.path.join(VIDEO, "src", "race-data-v2.json")))
    import race_post
    cap = race_post.caption(data, meta, list(dict.fromkeys(credits)))
    open(os.path.join(state, "race_caption.txt"), "w", encoding="utf-8").write(cap)
    if not a.theme:  # 順番どおりに作った時だけ一巡の状態を進める
        cyc.setdefault("done", []).append(theme)
        cyc["last_built_date"] = now.date().isoformat()
        cyc["last_theme"] = theme
        cyc.setdefault("fail", {}).pop(theme, None)
    status.update({
        "theme": theme, "built_key": key,
        "data_through": through, "built_at": now.isoformat(timespec="seconds"), "url": url,
        "leaders": [c["en"] for c in cuts], "photos": record, "names_missing": meta["names_missing"],
        "render_sec": round(render_sec), "caption": cap,
        "photo_history": (status.get("photo_history", []) + [r["photo"]["key"] for r in record if r["photo"]])[-40:],
    })
    status["last_run"] = {"at": now.isoformat(timespec="seconds"), "result": "built"}

    go, why = post_decision(cfg, status, key, now, force_post, switch_on(os.environ.get("RACE_POST")))
    if a.local and go:
        go, why = False, "--local なので投稿しない（スイッチ判定は「投稿する」）"
    posted = ""
    if go:
        import reel_post as RP
        if not RP.token():  # reel_post と同じ: トークンが無ければ投稿は飛ばす（失敗回数に数えない）
            go, why = False, "IG トークンが無いので投稿は飛ばす（動画は作った）"
    if go:
        import race_post as RPo
        if status.get("attempt_data_through") != key:
            status["reel_attempts"] = 0
        status["attempt_data_through"] = key
        try:
            rid, plink = RPo.post(url, cap, cfg["share_to_feed"], cfg["story"])
            now_s = datetime.now(JST).isoformat(timespec="seconds")
            status.update(reel_media_id=rid, posted_data_through=key, reel_posted_at=now_s)
            if cfg["story"]:   # リールのままストーリーにシェアする待ちに積む（別アップはしない）
                status.update(share_status="pending", reel_permalink=plink, reel_published_at=now_s)
            status.pop("reel_error", None)
            posted = f"投稿した reel={rid}（シェア待ち）"
        except Exception as e:  # noqa: BLE001
            status["reel_attempts"] = status.get("reel_attempts", 0) + 1
            status["reel_error"] = str(e)[:500]
            posted = f"投稿失敗（{status['reel_attempts']}/{MAX_ATTEMPTS}回目）: {e}"
    save_state()
    summary([
        "## 推移リール",
        f"- テーマ: {theme}（{tcfg['title']}）・{why_day}・今の一巡で済み {cyc.get('done', [])}",
        f"- データ: {meta['display_start']}〜{through}（現地・{meta['days']}日・{meta['games']}試合）",
        f"- 最終の1位: {meta['leaders_final'][0]['ja'] or meta['leaders_final'][0]['en']}（{meta['leaders_final'][0]['value']}{tcfg['unit']}）",
        f"- 背景の1位: {' → '.join(c['en'] for c in cuts)}",
        f"- 写真: " + " / ".join(f"{r['player']}={r['photo']['key'] + ' ' + r['photo']['credit'] if r['photo'] else '無し'}" for r in record),
        f"- 名前が辞書に無い選手: {', '.join(meta['names_missing']) or 'なし'}（名前の出どころ {meta['names_source']}）",
        f"- 音声: {'あり' if audio else 'なし'}・長さ {dur:.2f}秒・書き出し {render_sec:.0f}秒",
        f"- 動画: {url or out}",
        f"- 投稿: {posted or why}",
    ])
    return 0


if __name__ == "__main__":
    sys.exit(main())
