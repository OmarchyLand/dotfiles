#!/usr/bin/env bash
# Claude Code status line for API-key billing: model, this session's cost, and
# what this API key has spent today and this month (across all sessions on
# this machine). Totals come from a local ledger, keyed by a fingerprint of the
# key so sessions on any other key are not counted.

# One jq call for all three fields (tab-separated; empty session -> "").
IFS=$'\t' read -r model cost session < <(
  jq -r '[.model.display_name // "?", .cost.total_cost_usd // 0, .session_id // ""] | @tsv'
)

out="$model | session \$$(printf '%.2f' "$cost")"

if [[ -z ${ANTHROPIC_API_KEY:-} || -z $session ]]; then
  printf '%s' "$out"
  exit 0
fi

# Never store the key itself: a short hash identifies it.
fp=$(printf '%s' "$ANTHROPIC_API_KEY" | sha256sum)
fp=${fp:0:12}
dir="${XDG_STATE_HOME:-$HOME/.local/state}/claude-spend"
[[ -d $dir ]] || mkdir -p "$dir"
ledger="$dir/$fp.tsv"   # date <TAB> session_id <TAB> cost (one row per session)
printf -v today '%(%F)T' -1
printf -v mon_name '%(%b)T' -1

# Update this session's row (cost is cumulative per session) and sum today's
# and this month's rows, in one awk pass under the lock.
read -r day_total month_total < <(
  {
    flock 9
    [[ -e $ledger ]] || : >"$ledger"
    awk -F'\t' -v OFS='\t' -v s="$session" -v c="$cost" -v d="$today" -v tmp="$ledger.tmp" '
      $2 == s { $3 = c; found = 1 }
      { print > tmp; if ($1 == d) day += $3; if (substr($1, 1, 7) == substr(d, 1, 7)) mon += $3 }
      END {
        if (!found) { print d, s, c > tmp; day += c; mon += c }
        printf "%.2f %.2f\n", day, mon
      }
    ' "$ledger" && mv "$ledger.tmp" "$ledger"
  } 9>"$ledger.lock"
)

out+=" | today \$$day_total | $mon_name \$$month_total"
printf '%s' "$out"
