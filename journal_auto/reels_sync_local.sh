#!/bin/zsh
# 610 VIDEO リール同期のローカル実行ラッパー（launchdから毎朝07:00に起動）
# 2026-08-31変更: launchd配下プロセスはmacOS TCCでDesktop配下にアクセスできないため、
# Desktop外の専用クローン ~/.claude/state/610_sixten_sync で pull→同期→push する方式に変更。
# push すれば GitHub Actions が surge 両ドメインへ公開する。Desktopの作業リポジトリは触らない。
# CHANGEDのときだけ対象ファイルをcommit→push（=公開）。それ以外は何もしない。
REPO="$HOME/.claude/state/610_sixten_sync"
LOG="$REPO/journal_auto/logs/reels_sync.log"
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

cd "$REPO" || exit 1
mkdir -p journal_auto/logs

# 同期前に必ず最新化（クラウド記事パイプライン等が先にpushしていることが多い）
git pull --rebase >> "$LOG" 2>&1

OUT=$(python3 journal_auto/reels_sync.py 2>>"$LOG")
CODE=$?
echo "$(date '+%Y-%m-%d %H:%M:%S') exit=$CODE $OUT" >> "$LOG"

if [ $CODE -eq 0 ] && [[ "$OUT" == CHANGED:* ]]; then
  # 変更範囲が想定内（index.htmlとreelアセット）かを確認してからcommit
  UNEXPECTED=$(git status --porcelain | grep -v -E "site/journal/index\.html|site/assets/reel-")
  if [ -n "$UNEXPECTED" ]; then
    echo "$(date '+%Y-%m-%d %H:%M:%S') SKIP_COMMIT: 想定外の変更あり: $UNEXPECTED" >> "$LOG"
    exit 1
  fi
  git add site/journal/index.html site/assets
  git commit -m "journal: 610 VIDEOを最新リール4本に自動更新 (reels_sync)" >> "$LOG" 2>&1
  git push >> "$LOG" 2>&1 || { git pull --rebase >> "$LOG" 2>&1 && git push >> "$LOG" 2>&1; }
fi

# ---- 得点リールの試合映像（#36d・2026-12-07 追記。plist は増やさない＝この毎朝の起動に相乗り）----
# score_clip.py が、作られて26時間以内でまだ Release「score-clips」に記録の無い得点記事について
# 公式 TikTok / Shorts の単発 → 公式ハイライト の順で背景 clip を作り、Release に置いて video-build.yml を ids 指定で起動する。
# Actions 側（video_build.py）は記録が置かれるまで SCORE_CLIP_WAIT_H(26)時間 その記事を作らずに待つ。
# 手元の checkout は古いことがあるので、記事一覧は origin/main のものを使う。
# 判定モデル（torch・open_clip・transformers）の入った python が無ければ何もしない（写真版のまま）。
SCORE_PY="${SCORE_CLIP_PY:-$REPO/journal_auto/.venv_score/bin/python}"
SCORE_LOG="$REPO/journal_auto/logs/score_clip.log"
if [ -x "$SCORE_PY" ] && [ "${SCORE_CLIP_OFF:-0}" != "1" ]; then
  SQ=$(mktemp -t score_queue)
  if git fetch -q origin main >> "$SCORE_LOG" 2>&1 && git show origin/main:journal_auto/ig_queue.json > "$SQ" 2>>"$SCORE_LOG" \
     && git show origin/main:journal_auto/score_clip.py > /dev/null 2>&1; then
    SW=$(mktemp -d -t score_clip_wt)
    # score_clip.py 一式も origin/main の版で動かす（手元の古い版・未コミットの変更を使わない）
    git worktree add -q --detach "$SW" origin/main >> "$SCORE_LOG" 2>&1 && (
      cd "$SW" || exit 1
      # 写真版の写真の判定点数（IS1・2026-12-09 追記）。本番の Actions は torch が無いので、コート上の試合中か・
      # 焼き込みグラフィックの点数をここで写真索引（photolib_index.json の ps / espn_scores）に書いて main に push する。
      # score_clip が Release に記録を置くと Actions が写真版を作るので、その前に点数を push しておく。
      # 変わったのが索引だけの時だけ commit。push がぶつかったら rebase して1回だけやり直す（だめなら次の朝）。
      if [ "${PHOTO_SCORE_OFF:-0}" != "1" ] && [ -f journal_auto/photo_score.py ]; then
        PS_OUT=$(SCORE_CLIP_QUEUE="$SQ" "$SCORE_PY" journal_auto/photo_score.py --pending 26 2>&1 | tee -a "$REPO/journal_auto/logs/photo_score.log" | tail -1)
        echo "$(date '+%Y-%m-%d %H:%M:%S') photo_score: $PS_OUT"
        if [[ "$PS_OUT" == CHANGED:* ]] && [ -z "$(git status --porcelain | grep -v 'journal_auto/photolib_index.json')" ]; then
          git add journal_auto/photolib_index.json \
            && git commit -q -m "photolib: 写真の判定点数（コート上・焼き込みグラフィック）を更新 (photo_score)" \
            && { git push -q origin HEAD:main \
                 || { git fetch -q origin main && git rebase -q origin/main && git push -q origin HEAD:main; } \
                 || { git rebase --abort 2>/dev/null; echo "photo_score: push できなかった（次の朝にやり直す）"; }; }
        fi
      fi
      SCORE_CLIP_QUEUE="$SQ" "$SCORE_PY" journal_auto/score_clip.py --pending 26 --publish \
        --out-dir "$REPO/journal_auto/logs/score_clips" --work "$HOME/Library/Caches/610_score_clip"
    ) >> "$SCORE_LOG" 2>&1
    echo "$(date '+%Y-%m-%d %H:%M:%S') score_clip exit=$?" >> "$SCORE_LOG"
    git worktree remove --force "$SW" >> "$SCORE_LOG" 2>&1
  else
    echo "$(date '+%Y-%m-%d %H:%M:%S') score_clip SKIP: origin/main の記事一覧 または score_clip.py が取れない" >> "$SCORE_LOG"
  fi
  rm -f "$SQ"
else
  echo "$(date '+%Y-%m-%d %H:%M:%S') score_clip SKIP: $SCORE_PY が無い（または SCORE_CLIP_OFF=1）" >> "$SCORE_LOG"
fi
