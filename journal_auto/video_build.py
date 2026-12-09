#!/usr/bin/env python3
"""ig_queue.json の記事 → 縦型ニュース動画（mp4）を自動で作って GitHub Release「videos」に置く

GitHub Actions（.github/workflows/video-build.yml）が ig_queue.json の push で起動して叩く。
クリスの操作はゼロ（2026-09-14 クリス指示「俺は1つも動きたくない。完全自動で記事が作られる形がいいんだ」）。

    python3 journal_auto/video_build.py                 # まだ動画が無い記事を最大6本
    python3 journal_auto/video_build.py 137 --force     # 指定記事を作り直す
    python3 journal_auto/video_build.py 137 --no-upload # ローカル確認（journal_video/out/ に書くだけ）

作ったかどうかの記録（video_status.json）は git に commit せず Release の添付ファイルとして置く。
commit すると push のたびに記事化ルーチンの webhook が空振りで起動してしまうため。
"""

import argparse, json, os, subprocess, sys, tempfile
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import video_input  # noqa: E402
import score_v2_check  # noqa: E402
import reel_gate  # noqa: E402

JST = timezone(timedelta(hours=9))
TAG = "videos"
STATUS = "video_status.json"
MAX_PER_RUN = 6

def gh(*args, check=True):
    return subprocess.run(["gh", *args], check=check, capture_output=True, text=True)


def repo():
    return os.environ.get("GITHUB_REPOSITORY") or gh("repo", "view", "--json", "nameWithOwner",
                                                     "-q", ".nameWithOwner").stdout.strip()


def ensure_release():
    if gh("release", "view", TAG, check=False).returncode != 0:
        gh("release", "create", TAG, "--title", "610 JOURNAL 縦型ニュース動画",
           "--notes", "journal_auto/video_build.py が記事ごとに自動で置く縦型動画（1080x1920）。")


def load_status(upload):
    if upload:
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, STATUS)
            if gh("release", "download", TAG, "-p", STATUS, "-O", p, check=False).returncode == 0:
                return json.load(open(p, encoding="utf-8"))
        return {}
    p = os.path.join(video_input.VIDEO, "out", STATUS)
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}


def save_status(status, upload):
    p = os.path.join(video_input.VIDEO, "out", STATUS)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    if upload:
        gh("release", "upload", TAG, p, "--clobber")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--force", action="store_true", help="動画があっても作り直す")
    ap.add_argument("--no-upload", action="store_true", help="Release に上げない（ローカル確認用）")
    ap.add_argument("--max", type=int, default=0,
                    help=f"1回の上限。0（既定）なら記事番号を指定した時は無制限、"
                         f"指定しない時は {MAX_PER_RUN} 本")
    args = ap.parse_args()
    upload = not args.no_upload

    if upload:
        ensure_release()
    status = load_status(upload)
    items = json.load(open(video_input.QUEUE, encoding="utf-8"))["items"]
    want = {str(i).zfill(3) for i in args.ids}
    # 記事番号を名指しした時は「その本数を作りたい」意思表示なので上限をかけない。
    # 上限は自動実行（番号なし＝新着ぜんぶ）が長時間ジョブになるのを防ぐためのもの。
    limit = args.max if args.max > 0 else (len(items) if want else MAX_PER_RUN)
    cand = [it for it in items
            if (not want or it["id"] in want) and it.get("state") != "skipped"
            and (args.force or it["id"] not in status)]
    # 中身のない怪我・欠場記事は動画にしない（reel_gate.py・2026-12-06）。作らなければ投稿もされない
    passed = []
    for it in cand:
        ok, why = reel_gate.check(it, items=items)
        if ok:
            passed.append(it)
        else:
            print(f"[gate] {it['id']} はリールにしない: {' / '.join(why)}")
    cand = passed
    # 得点型（#36d）: Mac の score_clip.py が試合映像の記録を Release「score-clips」に置くまで、作られて
    # SCORE_CLIP_WAIT_H 時間は作らずに待つ（待つ間に写真版で出してしまわない）。過ぎたら記録が無くても写真版で作る。
    # Mac は置いた後に video-build.yml を ids 指定で起動する。0 なら待たない（従来どおり）。
    wait_h = float(os.environ.get("SCORE_CLIP_WAIT_H", "26"))
    if wait_h > 0 and not want:
        have = None
        keep = []
        now = datetime.now(JST)
        for it in cand:
            if (it.get("video") or {}).get("template") == "score":
                if have is None:
                    r = gh("release", "view", video_input.SCORE_CLIP_TAG, "--json", "assets", "-q", ".assets[].name",
                           check=False)
                    have = set(r.stdout.split()) if r.returncode == 0 else set()
                local = os.path.exists(os.path.join(video_input.SCORE_CLIPS, f"{it['id']}.json"))
                try:
                    age_h = (now - datetime.fromisoformat(it["created"])).total_seconds() / 3600
                except (KeyError, ValueError):
                    age_h = wait_h
                if not local and f"{it['id']}.json" not in have and age_h < wait_h:
                    print(f"[score] {it['id']} は試合映像の記録待ち（{age_h:.1f}/{wait_h:g} 時間）→ 今回は作らない")
                    continue
            keep.append(it)
        cand = keep
    todo = cand[:limit]
    if len(cand) > len(todo):
        rest = [it["id"] for it in cand[len(todo):]]
        print(f"※ 上限 {limit} 本で打ち切り。未処理 {len(rest)} 本: {' '.join(rest)}")
    if not todo:
        print("新しく作る動画はない")
        return

    failed = 0
    for it in todo:
        try:
            # ライブラリ写真を連続で使い回さないよう、ほかの記事での使用回数を渡す
            res = video_input.build(it["id"], used=video_input.library_used(status, it["id"]))
            rel = os.path.relpath(res["json"], video_input.VIDEO)
            subprocess.run(["npx", "tsx", "scripts/render.ts", rel], cwd=video_input.VIDEO, check=True)
            mp4 = os.path.join(video_input.VIDEO, "out", f"{res['slug']}.mp4")
            v2check = None
            if res["template"] == "score2" and res["route"].startswith("clip "):
                # 写真版も template score2（main の ScoreVideoV2 写真版）なので、試合映像（route "clip ..."）の時だけ測る。
                # 得点の型 V2: チェック表の機械の行を全部測る。1行でも ❌ なら写真版で作り直す（クリス選択「取れない日＝写真版」）
                chk = score_v2_check.check(res["json"], mp4)
                v2check = {k: v for k, v in chk["rows"].items()}
                with open(os.path.join(video_input.VIDEO, "out", f"{res['slug']}.check.json"), "w",
                          encoding="utf-8") as f:
                    json.dump(chk, f, ensure_ascii=False, indent=2)
                bad = [k for k, v in chk["rows"].items() if v["ok"] is False]
                if bad:
                    print(f"[v2] {it['id']} 機械チェック不合格 {bad} → 写真版で作り直す")
                    res = video_input.build(it["id"], used=video_input.library_used(status, it["id"]),
                                            photo_only=True)
                    rel = os.path.relpath(res["json"], video_input.VIDEO)
                    subprocess.run(["npx", "tsx", "scripts/render.ts", rel], cwd=video_input.VIDEO, check=True)
                    mp4 = os.path.join(video_input.VIDEO, "out", f"{res['slug']}.mp4")
                else:
                    print(f"[v2] {it['id']} 機械チェック合格（画像係の行は未判定）")
            url = ""
            if upload:
                gh("release", "upload", TAG, mp4, "--clobber")
                url = f"https://github.com/{repo()}/releases/download/{TAG}/{res['slug']}.mp4"
                # 記事ページ用の軽量版(site/assets/journal/video/)は 2026-10-29 に廃止。
                # Surge の容量上限を圧迫したため、動画は Release だけに置く。
            status[it["id"]] = {"slug": res["slug"], "url": url or mp4, "route": res["route"],
                                "credit": res["credit"], "template": res["template"],
                                **({"v2_fail": [k for k, v in v2check.items() if v["ok"] is False]}
                                   if v2check else {}),
                                "built_at": datetime.now(JST).isoformat(timespec="seconds")}
            save_status(status, upload)
            print(f"[done] {it['id']} {url or mp4}")
        except video_input.NoPhoto as e:
            # フリー画像では作らない方針なので失敗扱いにしない。記録して次回以降は飛ばす
            # （ライブラリに写真を足したら `video_build.py NNN --force` で作り直す）。
            # 既に動画がある記事（--force の作り直し）は記録を上書きしない＝投稿済みの記録を消さない。
            if not status.get(it["id"], {}).get("built_at"):
                status[it["id"]] = {"no_photo": str(e)[:300],
                                    "checked_at": datetime.now(JST).isoformat(timespec="seconds")}
                save_status(status, upload)
            print(f"[skip] {it['id']}: {e}")
        except Exception as e:
            failed += 1
            print(f"[fail] {it['id']}: {e}", file=sys.stderr)
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
