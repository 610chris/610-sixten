#!/bin/zsh
# 610 VIDEO リール同期のローカル実行ラッパー（launchdから毎朝07:00に起動）
# CHANGEDのときだけ対象ファイルをcommit→push（=公開）。それ以外は何もしない。
REPO="/Users/muuetemuneokirisuchan/Desktop/my-ai-agent/610_sixten"
LOG="$REPO/journal_auto/logs/reels_sync.log"
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"

cd "$REPO" || exit 1
mkdir -p journal_auto/logs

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
      cd "$SW" && SCORE_CLIP_QUEUE="$SQ" "$SCORE_PY" journal_auto/score_clip.py --pending 26 --publish \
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
