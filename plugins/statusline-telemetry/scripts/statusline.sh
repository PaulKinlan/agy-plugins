#!/usr/bin/env bash
# Two-line adaptive status bar for Antigravity CLI (agy).
# Displays current dir, git branch/dirty/ahead-behind, last command telemetry,
# agent state, model/effort/mode, context bar, quota, and active counts.

set -u

# ─── Standard 16-color ANSI palette (theme-safe) ─────────────────────────────
R=$'\033[0m'
B=$'\033[1m'
D=$'\033[2m'
I=$'\033[3m'

FG_RED=$'\033[31m'
FG_GREEN=$'\033[32m'
FG_YELLOW=$'\033[33m'
FG_BLUE=$'\033[34m'
FG_MAGENTA=$'\033[35m'
FG_CYAN=$'\033[36m'
FG_WHITE=$'\033[37m'

FG_GRAY=$'\033[90m'
FG_BRIGHT_RED=$'\033[91m'
FG_BRIGHT_GREEN=$'\033[92m'
FG_BRIGHT_YELLOW=$'\033[93m'
FG_BRIGHT_BLUE=$'\033[94m'
FG_BRIGHT_MAGENTA=$'\033[95m'
FG_BRIGHT_CYAN=$'\033[96m'
FG_BRIGHT_WHITE=$'\033[97m'

SEP="${FG_GRAY} │ ${R}"

PAYLOAD="$(cat 2>/dev/null || true)"
[ -n "$PAYLOAD" ] || PAYLOAD='{}'

# ─── Single jq pass with mapfile -t (safe for empty lines) ───────────────────
mapfile -t FIELDS < <(
  printf '%s' "$PAYLOAD" | jq -r '
    def clean: tostring | gsub("[\\r\\n\\t]+"; " ");
    (if .quota | type == "object" then
      (.quota | to_entries | map(select(.value.remaining_fraction != null)) | sort_by(.value.remaining_fraction) | first // null)
     else null end) as $q |
    ((.agent_state // "idle") | clean),
    ((.workspace.current_dir // .cwd // "") | clean),
    ((.vcs.branch // "") | clean),
    ((.vcs.dirty // false) | clean),
    ((.model.display_name // "") | clean),
    ((.model.effort // "") | clean),
    ((.cycle_mode // "") | clean),
    ((.context_window.used_percentage // 0) | tostring),
    ((.sandbox.enabled // false) | clean),
    ((.artifact_count // 0) | tostring),
    ((if .subagents | type == "array" then ([.subagents[] | select(.status == "running")] | length) else 0 end) | tostring),
    ((.task_count // 0) | tostring),
    ((.tool_confirmation_pending // false) | clean),
    ((.pending_input_count // 0) | tostring),
    ((.terminal_width // 100) | tostring),
    ((.conversation_id // "") | clean),
    (if $q != null then ($q.value.remaining_fraction | tostring) else "" end),
    (if $q != null and ($q.value.reset_in_seconds != null) then ($q.value.reset_in_seconds | tostring) else "" end)
  ' 2>/dev/null || printf 'idle\n\n\nfalse\n\n\n\n0\nfalse\n0\n0\n0\nfalse\n0\n100\n\n\n\n'
)

STATE="${FIELDS[0]:-idle}"
DIR="${FIELDS[1]:-}"
VCS_BRANCH="${FIELDS[2]:-}"
VCS_DIRTY="${FIELDS[3]:-false}"
MODEL="${FIELDS[4]:-}"
EFFORT="${FIELDS[5]:-}"
CYCLE_MODE="${FIELDS[6]:-}"
USED_PCT_RAW="${FIELDS[7]:-0}"
SANDBOX="${FIELDS[8]:-false}"
ARTIFACTS="${FIELDS[9]:-0}"
RUNNING_SUBAGENTS="${FIELDS[10]:-0}"
BG_TASKS="${FIELDS[11]:-0}"
CONFIRM_PENDING="${FIELDS[12]:-false}"
PENDING_INPUT="${FIELDS[13]:-0}"
COLS_RAW="${FIELDS[14]:-100}"
CONV_ID="${FIELDS[15]:-}"
QUOTA_FRAC="${FIELDS[16]:-}"
QUOTA_RESET_SEC="${FIELDS[17]:-}"

# Ensure integer defaults
COLS="${COLS_RAW%%.*}"
[[ "$COLS" =~ ^[0-9]+$ ]] || COLS=100
[[ "$ARTIFACTS" =~ ^[0-9]+$ ]] || ARTIFACTS=0
[[ "$RUNNING_SUBAGENTS" =~ ^[0-9]+$ ]] || RUNNING_SUBAGENTS=0
[[ "$BG_TASKS" =~ ^[0-9]+$ ]] || BG_TASKS=0
[[ "$PENDING_INPUT" =~ ^[0-9]+$ ]] || PENDING_INPUT=0

# ─── Helpers ─────────────────────────────────────────────────────────────────
format_duration_ms() {
  local ms="${1:-0}"
  [[ "$ms" =~ ^[0-9]+$ ]] || ms=0
  if [ "$ms" -lt 1000 ]; then
    printf '%dms' "$ms"
  elif [ "$ms" -lt 60000 ]; then
    local whole=$((ms / 1000))
    local tenth=$(((ms % 1000) / 100))
    printf '%d.%ds' "$whole" "$tenth"
  else
    local total_s=$((ms / 1000))
    local mins=$((total_s / 60))
    local secs=$((total_s % 60))
    printf '%dm%02ds' "$mins" "$secs"
  fi
}

format_age_sec() {
  local s="${1:-0}"
  [[ "$s" =~ ^[0-9]+$ ]] || s=0
  if [ "$s" -lt 5 ]; then
    printf 'now'
  elif [ "$s" -lt 60 ]; then
    printf '%ds ago' "$s"
  elif [ "$s" -lt 3600 ]; then
    printf '%dm ago' "$((s / 60))"
  elif [ "$s" -lt 86400 ]; then
    printf '%dh ago' "$((s / 3600))"
  else
    printf '%dd ago' "$((s / 86400))"
  fi
}

format_reset_sec() {
  local s="${1%%.*}"
  [[ "$s" =~ ^[0-9]+$ ]] || { printf ''; return; }
  if [ "$s" -lt 60 ]; then
    printf '%ds' "$s"
  elif [ "$s" -lt 3600 ]; then
    printf '%dm' "$((s / 60))"
  elif [ "$s" -lt 86400 ]; then
    local h=$((s / 3600))
    local m=$(((s % 3600) / 60))
    if [ "$m" -gt 0 ]; then
      printf '%dh%dm' "$h" "$m"
    else
      printf '%dh' "$h"
    fi
  else
    local d=$((s / 86400))
    local h=$(((s % 86400) / 3600))
    if [ "$h" -gt 0 ]; then
      printf '%dd%dh' "$d" "$h"
    else
      printf '%dd' "$d"
    fi
  fi
}

truncate_str() {
  local s="$1"
  local max="$2"
  if [ "${#s}" -gt "$max" ]; then
    printf '%s…' "${s:0:$((max - 1))}"
  else
    printf '%s' "$s"
  fi
}

# ─── Directory Display ───────────────────────────────────────────────────────
DIR_DISP="$DIR"
if [ -n "$HOME" ] && [ "$DIR_DISP" = "$HOME" ]; then
  DIR_DISP="~"
elif [ -n "$HOME" ] && [[ "$DIR_DISP" == "$HOME/"* ]]; then
  DIR_DISP="~/${DIR_DISP#"$HOME/"}"
fi
[ -n "$DIR_DISP" ] || DIR_DISP="?"

if [ "$COLS" -lt 95 ]; then
  IFS='/' read -r -a PARTS <<< "$DIR_DISP"
  NUM_PARTS="${#PARTS[@]}"
  if [ "$NUM_PARTS" -gt 3 ]; then
    COMPACT="${PARTS[0]}"
    for ((i = 1; i < NUM_PARTS - 1; i++)); do
      SEG="${PARTS[$i]}"
      if [ -n "$SEG" ]; then
        COMPACT="${COMPACT}/${SEG:0:1}"
      else
        COMPACT="${COMPACT}/"
      fi
    done
    COMPACT="${COMPACT}/${PARTS[$((NUM_PARTS - 1))]}"
    DIR_DISP="$COMPACT"
  fi
fi

# ─── Git Display ─────────────────────────────────────────────────────────────
GIT_SEG=""
AHEAD=0
BEHIND=0
if [ -n "$DIR" ] && [ -d "$DIR" ] && command -v git >/dev/null 2>&1; then
  if [ -z "$VCS_BRANCH" ]; then
    VCS_BRANCH="$(timeout 0.5 git -C "$DIR" rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
    if [ "$VCS_BRANCH" = "HEAD" ]; then
      SHORT_SHA="$(timeout 0.5 git -C "$DIR" rev-parse --short HEAD 2>/dev/null || true)"
      [ -n "$SHORT_SHA" ] && VCS_BRANCH="@${SHORT_SHA}"
    fi
  fi

  if [ -n "$VCS_BRANCH" ]; then
    if [ "$VCS_DIRTY" != "true" ]; then
      DIRTY_LINE="$(timeout 0.5 git -C "$DIR" status --porcelain --ignore-submodules=dirty 2>/dev/null | head -n 1 || true)"
      [ -n "$DIRTY_LINE" ] && VCS_DIRTY="true"
    fi

    AB_OUT="$(timeout 0.5 git -C "$DIR" rev-list --left-right --count HEAD...@{u} 2>/dev/null || true)"
    if [ -n "$AB_OUT" ]; then
      AHEAD="$(printf '%s' "$AB_OUT" | awk '{print $1}')"
      BEHIND="$(printf '%s' "$AB_OUT" | awk '{print $2}')"
      [[ "$AHEAD" =~ ^[0-9]+$ ]] || AHEAD=0
      [[ "$BEHIND" =~ ^[0-9]+$ ]] || BEHIND=0
    fi
  fi
fi

if [ -n "$VCS_BRANCH" ]; then
  if [ "$VCS_DIRTY" = "true" ]; then
    GIT_SEG="  ${FG_BRIGHT_RED}⎇ ${VCS_BRANCH}${FG_BRIGHT_YELLOW}*${R}"
  else
    GIT_SEG="  ${FG_BRIGHT_BLUE}⎇ ${VCS_BRANCH}${R}"
  fi
  AB_STR=""
  [ "$AHEAD" -gt 0 ] && AB_STR="${AB_STR}↑${AHEAD}"
  if [ "$BEHIND" -gt 0 ]; then
    [ -n "$AB_STR" ] && AB_STR="${AB_STR} "
    AB_STR="${AB_STR}↓${BEHIND}"
  fi
  if [ -n "$AB_STR" ]; then
    GIT_SEG="${GIT_SEG} ${FG_CYAN}${AB_STR}${R}"
  fi
fi

# ─── Last Command Telemetry ──────────────────────────────────────────────────
CACHE_DIR="${HOME}/.gemini/antigravity-cli/cache/telemetry"
SAFE_CONV_ID="$(printf '%s' "$CONV_ID" | tr -cd 'A-Za-z0-9_-')"
TEL_FILE=""
if [ -n "$SAFE_CONV_ID" ] && [ -f "${CACHE_DIR}/${SAFE_CONV_ID}.json" ]; then
  TEL_FILE="${CACHE_DIR}/${SAFE_CONV_ID}.json"
elif [ -f "${CACHE_DIR}/latest.json" ]; then
  LATEST_CWD="$(jq -r '(.cwd // "")' "${CACHE_DIR}/latest.json" 2>/dev/null || true)"
  if [ -z "$SAFE_CONV_ID" ] || [ "$LATEST_CWD" = "$DIR" ]; then
    TEL_FILE="${CACHE_DIR}/latest.json"
  fi
fi

NOW_MS="$(date +%s%3N 2>/dev/null || echo 0)"
CMD_SEG="${FG_GRAY}⏱ no cmds yet${R}"

if [ -n "$TEL_FILE" ]; then
  mapfile -t TFIELDS < <(
    jq -r '
      def clean: tostring | gsub("[\\r\\n\\t]+"; " ");
      ((.current.state // "") | clean),
      ((.current.startedAtMs // 0) | tostring),
      ((.current.command // "") | clean),
      ((.last.finishedAtMs // 0) | tostring),
      ((.last.finishedAtLocal // "") | clean),
      ((.last.durationMs // 0) | tostring),
      ((.last.status // "") | clean),
      ((.last.command // "") | clean)
    ' "$TEL_FILE" 2>/dev/null || true
  )

  CUR_STATE="${TFIELDS[0]:-}"
  CUR_START_MS="${TFIELDS[1]:-0}"
  CUR_CMD="${TFIELDS[2]:-}"
  LAST_FIN_MS="${TFIELDS[3]:-0}"
  LAST_FIN_LOCAL="${TFIELDS[4]:-}"
  LAST_DUR_MS="${TFIELDS[5]:-0}"
  LAST_STATUS="${TFIELDS[6]:-}"
  LAST_CMD="${TFIELDS[7]:-}"

  CUR_START_MS="${CUR_START_MS%%.*}"
  LAST_FIN_MS="${LAST_FIN_MS%%.*}"
  LAST_DUR_MS="${LAST_DUR_MS%%.*}"
  [[ "$CUR_START_MS" =~ ^[0-9]+$ ]] || CUR_START_MS=0
  [[ "$LAST_FIN_MS" =~ ^[0-9]+$ ]] || LAST_FIN_MS=0
  [[ "$LAST_DUR_MS" =~ ^[0-9]+$ ]] || LAST_DUR_MS=0

  if [ "$CUR_STATE" = "running" ] && [ "$CUR_START_MS" -gt 0 ]; then
    ELAPSED_MS=$((NOW_MS - CUR_START_MS))
    [ "$ELAPSED_MS" -lt 0 ] && ELAPSED_MS=0
    ELAPSED_FMT="$(format_duration_ms "$ELAPSED_MS")"
    SHORT_CUR="$(truncate_str "$CUR_CMD" 28)"
    if [ -n "$SHORT_CUR" ] && [ "$COLS" -ge 95 ]; then
      CMD_SEG="${FG_BRIGHT_CYAN}${B}⟳ ${ELAPSED_FMT}${R} ${FG_BRIGHT_YELLOW}${SHORT_CUR}${R}"
    else
      CMD_SEG="${FG_BRIGHT_CYAN}${B}⟳ ${ELAPSED_FMT}${R}"
    fi
  elif [ "$LAST_FIN_MS" -gt 0 ]; then
    AGE_SEC=$(((NOW_MS - LAST_FIN_MS) / 1000))
    [ "$AGE_SEC" -lt 0 ] && AGE_SEC=0
    DUR_FMT="$(format_duration_ms "$LAST_DUR_MS")"
    AGE_FMT="$(format_age_sec "$AGE_SEC")"
    if [ "$LAST_STATUS" = "error" ]; then
      MARK="${FG_BRIGHT_RED}${B}✗${R}"
    else
      MARK="${FG_BRIGHT_GREEN}${B}✓${R}"
    fi
    TIME_STR="${FG_WHITE}${LAST_FIN_LOCAL}${R} ${FG_GRAY}(${DUR_FMT}, ${AGE_FMT})${R}"
    if [ "$COLS" -ge 115 ] && [ -n "$LAST_CMD" ]; then
      SHORT_LAST="$(truncate_str "$LAST_CMD" 28)"
      CMD_SEG="${MARK} ${TIME_STR} ${FG_GRAY}${SHORT_LAST}${R}"
    else
      CMD_SEG="${MARK} ${TIME_STR}"
    fi
  fi
fi

LINE1="${FG_BRIGHT_WHITE}${B}${DIR_DISP}${R}${GIT_SEG}${SEP}${CMD_SEG}"

# ─── Line 2: Agent State ─────────────────────────────────────────────────────
STATE_UPPER="$(printf '%s' "$STATE" | tr '[:lower:]' '[:upper:]')"
case "$STATE" in
  idle)           STATE_BADGE="${FG_BRIGHT_GREEN}${B}● READY${R}" ;;
  working)        STATE_BADGE="${FG_BRIGHT_CYAN}${B}⚙ WORKING${R}" ;;
  tool_use)       STATE_BADGE="${FG_BRIGHT_MAGENTA}${B}◈ TOOL${R}" ;;
  thinking)       STATE_BADGE="${FG_BRIGHT_YELLOW}${B}◆ THINKING${R}" ;;
  reviewing)      STATE_BADGE="${FG_BRIGHT_YELLOW}${B}◆ REVIEW${R}" ;;
  authenticating) STATE_BADGE="${FG_BRIGHT_YELLOW}${B}◆ AUTH${R}" ;;
  initializing)   STATE_BADGE="${FG_CYAN}${B}● INIT${R}" ;;
  error)          STATE_BADGE="${FG_BRIGHT_RED}${B}✖ ERROR${R}" ;;
  *)              STATE_BADGE="${FG_WHITE}${B}● ${STATE_UPPER}${R}" ;;
esac

LINE2="$STATE_BADGE"

# ─── Model / Effort / Cycle Mode ─────────────────────────────────────────────
MODEL_SEG=""
if [ -n "$MODEL" ]; then
  MODEL_SEG="${FG_BRIGHT_MAGENTA}${I}${MODEL}${R}"
  if [ -n "$EFFORT" ] && [[ "${MODEL,,}" != *"(${EFFORT,,})"* ]]; then
    MODEL_SEG="${MODEL_SEG} ${FG_GRAY}(${EFFORT})${R}"
  fi
fi
if [ -n "$CYCLE_MODE" ]; then
  MODE_LABEL="${FG_YELLOW}[${CYCLE_MODE}]${R}"
  if [ -n "$MODEL_SEG" ]; then
    MODEL_SEG="${MODEL_SEG} ${MODE_LABEL}"
  else
    MODEL_SEG="$MODE_LABEL"
  fi
fi
[ -n "$MODEL_SEG" ] && LINE2="${LINE2}${SEP}${MODEL_SEG}"

# ─── Context Window Bar ──────────────────────────────────────────────────────
PCT_NUM="$(LC_NUMERIC=C awk -v v="$USED_PCT_RAW" 'BEGIN { if (v+0 < 0) print 0; else if (v+0 > 100) print 100; else printf "%.1f", v+0 }' 2>/dev/null || echo "0.0")"
PCT_INT="$(LC_NUMERIC=C awk -v v="$PCT_NUM" 'BEGIN { printf "%d", v+0 }' 2>/dev/null || echo "0")"
[[ "$PCT_INT" =~ ^[0-9]+$ ]] || PCT_INT=0

if [ "$PCT_INT" -ge 85 ]; then
  BAR_COLOR="$FG_BRIGHT_RED"
elif [ "$PCT_INT" -ge 60 ]; then
  BAR_COLOR="$FG_BRIGHT_YELLOW"
else
  BAR_COLOR="$FG_BRIGHT_WHITE"
fi

if [ "$COLS" -ge 95 ]; then
  BAR_LEN=10
  FILLED=$((PCT_INT * BAR_LEN / 100))
  REM=$(((PCT_INT * BAR_LEN) % 100))
  BAR=""
  for ((i = 0; i < BAR_LEN; i++)); do
    if [ "$i" -lt "$FILLED" ]; then
      BAR="${BAR}█"
    elif [ "$i" -eq "$FILLED" ]; then
      if [ "$REM" -ge 75 ]; then
        BAR="${BAR}▓"
      elif [ "$REM" -ge 50 ]; then
        BAR="${BAR}▒"
      elif [ "$REM" -ge 25 ]; then
        BAR="${BAR}░"
      else
        BAR="${BAR}·"
      fi
    else
      BAR="${BAR}·"
    fi
  done
  LINE2="${LINE2}${SEP}${FG_GRAY}ctx${R} ${BAR_COLOR}${BAR}${R} ${BAR_COLOR}${PCT_NUM}%${R}"
else
  LINE2="${LINE2}${SEP}${FG_GRAY}ctx${R} ${BAR_COLOR}${PCT_INT}%${R}"
fi

# ─── Quota ───────────────────────────────────────────────────────────────────
if [ -n "$QUOTA_FRAC" ]; then
  QUOTA_PCT="$(LC_NUMERIC=C awk -v v="$QUOTA_FRAC" 'BEGIN { p = v * 100; if (p < 0) p = 0; if (p > 100) p = 100; printf "%d", p + 0.5 }' 2>/dev/null || echo "")"
  if [[ "$QUOTA_PCT" =~ ^[0-9]+$ ]]; then
    if [ "$QUOTA_PCT" -le 15 ]; then
      Q_COLOR="$FG_BRIGHT_RED"
    elif [ "$QUOTA_PCT" -le 40 ]; then
      Q_COLOR="$FG_BRIGHT_YELLOW"
    else
      Q_COLOR="$FG_GREEN"
    fi
    Q_SEG="${FG_GRAY}quota${R} ${Q_COLOR}${QUOTA_PCT}%${R}"
    if [ "$COLS" -ge 95 ] && [ -n "$QUOTA_RESET_SEC" ]; then
      RESET_FMT="$(format_reset_sec "$QUOTA_RESET_SEC")"
      [ -n "$RESET_FMT" ] && Q_SEG="${Q_SEG} ${FG_GRAY}(${RESET_FMT})${R}"
    fi
    LINE2="${LINE2}${SEP}${Q_SEG}"
  fi
fi

# ─── Counts & Badges ─────────────────────────────────────────────────────────
[ "$RUNNING_SUBAGENTS" -gt 0 ] && LINE2="${LINE2}${SEP}${FG_CYAN}sub:${RUNNING_SUBAGENTS}${R}"
[ "$BG_TASKS" -gt 0 ] && LINE2="${LINE2}${SEP}${FG_YELLOW}tasks:${BG_TASKS}${R}"
[ "$ARTIFACTS" -gt 0 ] && LINE2="${LINE2}${SEP}${FG_BLUE}art:${ARTIFACTS}${R}"
[ "$PENDING_INPUT" -gt 0 ] && LINE2="${LINE2}${SEP}${FG_MAGENTA}q:${PENDING_INPUT}${R}"
if [ "$COLS" -ge 95 ] && [ "$SANDBOX" = "true" ]; then
  LINE2="${LINE2}${SEP}${FG_GREEN}sandbox${R}"
fi
if [ "$CONFIRM_PENDING" = "true" ]; then
  LINE2="${LINE2}${SEP}${FG_BRIGHT_YELLOW}${B}CONFIRM${R}"
fi

printf '%s\n%s\n' "$LINE1" "$LINE2"
