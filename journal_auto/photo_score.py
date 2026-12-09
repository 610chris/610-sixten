#!/usr/bin/env python3
"""Mac 側: 得点型の写真版で使う「写真の判定点数」を写真索引（photolib_index.json）に前もって書く（2026-12-09）。

本番（GitHub Actions の video-build.yml）は torch・open_clip を入れないので、score_photo_pick の
7.（コート上の試合中か）と 8.（焼き込みグラフィック）の点数を本番では計算できない。
そこで Mac（判定モデルの入った python）がこのスクリプトで点数を付けて索引に書き、本番は読むだけにする。
点数の無い写真・版（score_photo_pick.SCORE_VER）の違う写真は、本番では「判定不可＝使わない」。

書くもの（索引 JSON）:
  items[*].ps          = {"v": 版, "oc": コート上, "oc_top": 一番近い文, "gr": グラフィック}（写真索引の写真）
  espn_scores[url]     = 同じ形（ESPN の写真。索引には無いので記事ごとに候補を集めて付ける）
  photo_score          = {"model", "ver", "oncourt_min", "graphic_max", "days", "updated"}

付ける範囲（全18619件には付けない）:
  - 写真索引: 投稿日が今日から --days（既定 21）日以内で、写真選びが見る物（種類「チーム投稿」・投稿元がチーム公式IG・
    選手あり・OCR 済み）。写真選びの窓は「その試合の日〜翌々日」と「直近の1つ前の試合〜その試合の前日」
    （score_photo_pick.windows）で、記事は作られて26時間以内に作るので、21日あれば長い休み（オールスター）の後でも足りる。
  - ESPN: --ids の記事と、--pending 時間以内に作られた得点型の記事（ig_queue.json）について、本番と同じ候補
    （video_input.espn_candidates）を集めて付ける。古い（URL の日付が 60日より前）点数は落とす。
  - 一度計算した点数は --cache（既定 ~/Library/Caches/610_photo_score/scores.json）に貯め、
    publish_photolib.py が索引を作り直して "ps" が消えても、計算し直さずに戻す。

    <venv の python> journal_auto/photo_score.py --pending 26            # 毎朝（reels_sync_local.sh）
    <venv の python> journal_auto/photo_score.py --ids 1295 1317 --index <path>
終わりに1行 "CHANGED: …" か "UNCHANGED: …" を出す。
"""
import argparse, json, os, re, sys, tempfile
import datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import score_photo_pick as spk  # noqa: E402

INDEX = os.environ.get("PHOTOLIB_INDEX") or os.path.join(HERE, "photolib_index.json")
QUEUE = os.environ.get("SCORE_CLIP_QUEUE") or os.path.join(HERE, "ig_queue.json")
CACHE = os.path.expanduser("~/Library/Caches/610_photo_score/scores.json")
ESPN_KEEP_DAYS = 60
TEAM_ACCTS = set(spk.TEAM_IG.values())


def acct_of(e):
    return re.sub(r"\s*\(Instagram\)\s*$", "", (e.get("credit") or "").split("/")[-1]).strip().lstrip("@").lower()


def score_url(url, read):
    return spk.clip_scores(spk.load(read(url)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", default=INDEX)
    ap.add_argument("--queue", default=QUEUE)
    ap.add_argument("--cache", default=CACHE)
    ap.add_argument("--days", type=int, default=21)
    ap.add_argument("--today", help="今日の日付（試し用・既定は今日）")
    ap.add_argument("--ids", nargs="*", default=[])
    ap.add_argument("--pending", type=float, default=0, help="作られてこの時間以内の得点型の記事の ESPN 写真にも付ける")
    ap.add_argument("--no-espn", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    import score_detect as sd
    if not sd.available():
        print("UNCHANGED: 判定モデル（torch・open_clip）が無いので何もしない")
        return 2
    import video_input as vi

    doc = json.load(open(a.index, encoding="utf-8"))
    snap = lambda d: json.dumps({"i": [e.get("ps") for e in d.get("items") or []], "e": d.get("espn_scores") or {}},
                                sort_keys=True)
    before = snap(doc)
    try:
        cache = json.load(open(a.cache, encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        cache = {}
    today = dt.date.fromisoformat(a.today) if a.today else dt.date.today()
    since = (today - dt.timedelta(days=a.days)).isoformat()
    n_new = n_cache = n_fail = n_keep = 0

    def get(key, url):
        nonlocal n_new, n_cache, n_fail
        c = cache.get(key)
        if c and c.get("v") == spk.SCORE_VER:
            n_cache += 1
            return c
        try:
            ps = score_url(url, lambda u: vi.http_get(u, 60))
        except Exception as ex:
            n_fail += 1
            print(f"  点数を付けられない {key}: {ex}", flush=True)
            return None
        n_new += 1
        cache[key] = ps
        if n_new % 100 == 0:  # 途中で止まっても計算した分は残す
            print(f"  …新規 {n_new} 件", flush=True)
            if not a.dry_run:
                save_cache()
        return ps

    def save_cache():
        os.makedirs(os.path.dirname(a.cache), exist_ok=True)
        tmpc = a.cache + ".tmp"
        with open(tmpc, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
        os.replace(tmpc, a.cache)

    # 1) 写真索引（取り寄せは 8 本並列・64 件ずつ）
    todo = []
    for e in doc.get("items") or []:
        if (e.get("date") or "") < since or e.get("event") not in spk.OK_EVENTS or acct_of(e) not in TEAM_ACCTS \
                or not e.get("players") or "ocr" not in e:
            continue
        if (e.get("ps") or {}).get("v") == spk.SCORE_VER:
            n_keep += 1
            cache.setdefault(e["key"], e["ps"])
            continue
        c = cache.get(e["key"])
        if c and c.get("v") == spk.SCORE_VER:
            n_cache += 1
            e["ps"] = c
            continue
        todo.append(e)
    print(f"  索引: 付ける {len(todo)} 件（付け済み {n_keep}・キャッシュから {n_cache}）", flush=True)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(8) as ex:
        for i in range(0, len(todo), 64):
            chunk = todo[i:i + 64]
            for e, fut in zip(chunk, [ex.submit(vi.read_url, e["url"]) for e in chunk]):
                try:
                    e["ps"] = spk.clip_scores(spk.load(fut.result()))
                except Exception as exn:
                    n_fail += 1
                    print(f"  点数を付けられない {e['key']}: {exn}", flush=True)
                    continue
                n_new += 1
                cache[e["key"]] = e["ps"]
            print(f"  …{min(i + 64, len(todo))}/{len(todo)}", flush=True)
            if not a.dry_run and (i // 64) % 5 == 4:
                save_cache()

    # 2) ESPN（記事ごとの候補）
    espn = doc.get("espn_scores") or {}
    ids = [str(i).zfill(3) for i in a.ids]
    items = {}
    try:
        items = {str(it.get("id")).zfill(3): it for it in json.load(open(a.queue, encoding="utf-8"))["items"]}
    except (FileNotFoundError, ValueError, KeyError):
        pass
    if a.pending:
        now = dt.datetime.now(dt.timezone.utc)
        for aid, it in items.items():
            if (it.get("video") or {}).get("template") != "score" or it.get("state") == "skipped":
                continue
            try:
                made = dt.datetime.fromisoformat(it["created"])
            except (KeyError, ValueError):
                continue
            if (now - made).total_seconds() <= a.pending * 3600 and aid not in ids:
                ids.append(aid)
    if not a.no_espn:
        for aid in ids:
            it = items.get(aid)
            if not it:
                print(f"  [{aid}] 記事一覧に無い", flush=True)
                continue
            names = [s for s in it.get("subject") or [] if s.strip()]
            if not names:
                continue
            try:
                pick = spk.windows(vi.split_names(names)[0], dt.date.fromisoformat(it["date"][:10]))
            except Exception as ex:
                print(f"  [{aid}] 試合の日が取れない: {ex}", flush=True)
                continue
            if not pick:
                continue
            vi.SCORE_PICK = pick
            try:
                for name in vi.split_names(names)[:2]:
                    try:
                        cands = vi.espn_candidates(name, it) or []
                    except Exception as ex:
                        print(f"  [{aid}] ESPN 候補が取れない {name}: {ex}", flush=True)
                        continue
                    for url, _ in cands:
                        ps = espn.get(url) if (espn.get(url) or {}).get("v") == spk.SCORE_VER else get(url, url)
                        if ps:
                            espn[url] = ps
                            print(f"  [{aid}] ESPN {url} oc={ps['oc']} gr={ps['gr']}", flush=True)
            finally:
                vi.SCORE_PICK = None
    cut = (today - dt.timedelta(days=ESPN_KEEP_DAYS)).strftime("%Y%m%d")
    for url in list(espn):
        m = re.search(r"/photo/(\d{4})/(\d{4})/", url)
        if m and m[1] + m[2] < cut:
            del espn[url]

    doc["espn_scores"] = espn
    changed = before != snap(doc) or (doc.get("photo_score") or {}).get("ver") != spk.SCORE_VER
    if changed:
        doc["photo_score"] = {"model": spk.SCORE_MODEL, "ver": spk.SCORE_VER, "oncourt_min": spk.ONCOURT_MIN,
                              "graphic_max": spk.GRAPHIC_MAX, "days": a.days,
                              "updated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                              "about": "journal_auto/photo_score.py（Mac 側）が付けた写真の判定点数。本番は読むだけ"}
    summary = f"索引 新規{n_new}・キャッシュから{n_cache}・付け済み{n_keep}・失敗{n_fail} / ESPN {len(espn)}件"
    if a.dry_run or not changed:
        print(("UNCHANGED: " if not changed else "DRY: ") + summary)
        return 0
    save_cache()
    tmp = tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=os.path.dirname(os.path.abspath(a.index)),
                                      delete=False, suffix=".tmp")
    with tmp as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp.name, a.index)
    print("CHANGED: " + summary)
    return 0


if __name__ == "__main__":
    sys.exit(main())
