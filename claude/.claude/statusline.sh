#!/usr/bin/env bash
# Claude Code status line for API-key billing: model, this session's cost, and
# what this API key has spent today and this month (across all sessions on
# this machine). Totals come from a local ledger, keyed by a fingerprint of the
# key so sessions on any other key are not counted.
input=$(cat)

model=$(jq -r '.model.display_name // "?"' <<<"$input")
cost=$(jq -r '.cost.total_cost_usd // 0' <<<"$input")
session=$(jq -r '.session_id // empty' <<<"$input")

out="$model | session \$$(printf '%.2f' "$cost")"

if [[ -z ${ANTHROPIC_API_KEY:-} || -z $session ]]; then
  printf '%s' "$out"
  exit 0
fi

# Never store the key itself: a short hash identifies it.
fp=$(printf '%s' "$ANTHROPIC_API_KEY" | sha256sum | cut -c1-12)
dir="${XDG_STATE_HOME:-$HOME/.local/state}/claude-spend"
ledger="$dir/$fp.tsv"   # date <TAB> session_id <TAB> cost (one row per session)
mkdir -p "$dir"
today=$(date +%F)
month=${today:0:7}

# Update this session's row (cost is cumulative per session), then sum.
read -r day_total month_total < <(
  {
    flock 9
    touch "$ledger"
    awk -F'\t' -v OFS='\t' -v s="$session" -v c="$cost" -v d="$today" '
      $2 == s { $3 = c; found = 1 } { print }
      END { if (!found) print d, s, c }
    ' "$ledger" > "$ledger.tmp" && mv "$ledger.tmp" "$ledger"
    awk -F'\t' -v d="$today" -v m="$month" '
      $1 == d { day += $3 } substr($1, 1, 7) == m { mon += $3 }
      END { printf "%.2f %.2f\n", day, mon }
    ' "$ledger"
  } 9>"$ledger.lock"
)

out+=" | today \$$day_total | $(date +%b) \$$month_total"
printf '%s' "$out"
