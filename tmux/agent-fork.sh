# Forks the Copilot CLI session in a pane into a new pane beside it. Sends
# /fork, takes both session IDs from the new session's first events ("Forked
# from <original> as <fork>"), switches the pane back to the original with
# /resume, and resumes the fork in a split with the same launcher and flags.
# The original process keeps the fork open in the background, so the split
# answers Copilot's "Session in use" prompt with "Resume anyway". Each run
# appends a line to $XDG_STATE_HOME/tmux/agent-fork.log.
# Usage: tmux-agent-fork <pane>
pane=${1:?usage: tmux-agent-fork <pane>}
uuid='[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
state_dir="${COPILOT_HOME:-$HOME/.copilot}/session-state"
log="${XDG_STATE_HOME:-$HOME/.local/state}/tmux/agent-fork.log"
mkdir -p "${log%/*}"
started=$(date +%s)
marker=$(mktemp)
trap 'rm -f "$marker"' EXIT

note() {
  printf '%s %s %s (%ss)\n' "$(date '+%F %T')" "$pane" "$1" "$(($(date +%s) - started))" >>"$log"
}

fail() {
  note "failed: $1"
  tmux display-message -d 5000 "fork: $1"
  exit 0
}

# Copilot wraps long text itself, so match against the screen with all
# whitespace removed.
screen() {
  tmux capture-pane -p -J -t "$1" | tr -d '[:space:]'
}

session_name() {
  awk '
    block { sub(/^ +/, ""); print; exit }
    /^name: / {
      v = substr($0, 7)
      if (v ~ /^[|>]/) { block = 1; next }
      if (v ~ /^".*"$/) { v = substr(v, 2, length(v) - 2); gsub(/\\"/, "\"", v); gsub(/\\\\/, "\\", v) }
      else if (v ~ /^\047.*\047$/) { v = substr(v, 2, length(v) - 2); gsub(/\047\047/, "\047", v) }
      print v; exit
    }' "$state_dir/$1/workspace.yaml" 2>/dev/null || true
}

# Whether the pane shows session $1: Copilot titles the pane "<name> - GitHub
# Copilot" (with the current activity before the suffix while busy), and the
# status line at the bottom ends with the session ID.
shows() {
  local title name
  title=$(tmux display -p -t "$pane" '#{pane_title}')
  name=$(session_name "$1")
  if [[ -n $name && ($title == "$name - GitHub Copilot" || ($title == "$name - "* && $title == *" - GitHub Copilot")) ]]; then
    return 0
  fi
  [[ $(tmux capture-pane -p -t "$pane" | awk 'NF { l[++n] = $0 } END { for (i = n - 2; i <= n; i++) if (i > 0) print l[i] }' |
    tr -d '[:space:]') == *"$1" ]]
}

# The pane's processes, the shell and everything under it.
pane_pid=$(tmux display -p -t "$pane" '#{pane_pid}')
mapfile -t pids < <(ps -Ao pid=,ppid= | awk -v root="$pane_pid" '
  { kids[$2] = kids[$2] " " $1 }
  END { q = root; while (q != "") { n = split(q, a, " "); q = ""; for (i = 1; i <= n; i++) { print a[i]; q = q kids[a[i]] } } }')

# The command line that started Copilot: the pane's process or one of its
# children (usually the shell's `agency copilot ...`). awk reads all of ps's
# output: under pipefail, exiting early kills ps with SIGPIPE.
launch=$(ps -Ao pid=,ppid=,args= | awk -v p="$pane_pid" '
  !found && ($1 == p || $2 == p) && /copilot/ && !/copilot-runtime/ {
    found = 1; $1 = ""; $2 = ""; sub(/^ +/, ""); print }')
[ -n "$launch" ] || fail "no Copilot CLI in this pane"

# The badge refreshes every few seconds, so a busy one may be stale.
busy() { case $(tmux display -p -t "$pane" '#{@agent_state}') in working | input) return 0 ;; esac; return 1; }
if busy; then
  tmux-agent-status
  ! busy || fail "wait until the agent is idle"
fi
# What was typed in the input box, which sits between the last two horizontal
# rules (─ or ▄/▀, depending on Copilot's version) after a ❯ or ┃ marker.
# Copilot may show a suggested reply there, ending in "(Tab to insert)": the
# whole text when nothing is typed, the rest of it after typed text that starts
# it. Only its colour tells them apart, so text drawn in the hint's colour is
# dropped. Without a distinct colour, the suggestion counts as typed.
typed=$(tmux capture-pane -e -p -t "$pane" | awk '
  function sgr(params,   p, n, i) {
    n = split(params, p, ";")
    if (n == 0) { fg = ""; dim = 0 }
    for (i = 1; i <= n; i++) {
      if (p[i] == "" || p[i] == 0) { fg = ""; dim = 0 }
      else if (p[i] == 2) dim = 1
      else if (p[i] == 22) dim = 0
      else if (p[i] == 39) fg = ""
      else if ((p[i] == 38 || p[i] == 48) && p[i + 1] == 2) { if (p[i] == 38) fg = "2;" p[i + 2] ";" p[i + 3] ";" p[i + 4]; i += 4 }
      else if ((p[i] == 38 || p[i] == 48) && p[i + 1] == 5) { if (p[i] == 38) fg = "5;" p[i + 2]; i += 2 }
      else if ((p[i] >= 30 && p[i] <= 37) || (p[i] >= 90 && p[i] <= 97)) fg = p[i]
    }
  }
  /(─|▄|▀){20}/ { rule[++n] = NR } { line[NR] = $0 }
  END {
    if (n < 2) { print "?"; exit }
    fg = ""; dim = 0; m = 0
    for (i = rule[n - 1] + 1; i < rule[n]; i++) {
      rest = line[i]
      while (rest != "") {
        if (match(rest, /\033\[[0-9;]*m/)) {
          text = substr(rest, 1, RSTART - 1); params = substr(rest, RSTART + 2, RLENGTH - 3)
          rest = substr(rest, RSTART + RLENGTH)
        } else { text = rest; params = "-"; rest = "" }
        if (text != "") { seg[++m] = text; style[m] = fg "|" dim }
        if (params != "-") sgr(params)
      }
    }
    hint = ""
    for (i = 1; i <= m; i++) if (seg[i] ~ /insert\)/) hint = style[i]
    if (hint == "|0") hint = ""
    out = ""
    for (i = 1; i <= m; i++) if (hint == "" || style[i] != hint) out = out seg[i]
    gsub(/❯|┃|[[:space:]]/, "", out)
    print out
  }')
[ -z "$typed" ] || fail "clear the prompt first"

# Keep the flags, minus the ones that pick or name a session or give it a
# first prompt. ps joins the arguments with spaces, so a quoted value comes back
# as several words: drop everything up to the next flag.
args=()
read -r -a words <<<"$launch"
for ((i = 0; i < ${#words[@]}; i++)); do
  case ${words[i]} in
    -r | --resume | --resume=* | --session-id | --session-id=* | --continue | \
      --name | --name=* | -i | --interactive | --interactive=*)
      while [[ -n ${words[i + 1]:-} && ${words[i + 1]} != -* ]]; do i=$((i + 1)); done
      ;;
    *) args+=("${words[i]}") ;;
  esac
done

# Sessions this process already holds are touched too, so only a directory
# that didn't exist before /fork can be the fork.
declare -A existing=()
while IFS= read -r name; do existing[$name]=1; done < <(ls "$state_dir")
touch "$marker"
tmux send-keys -t "$pane" -l /fork
sleep 0.5
tmux send-keys -t "$pane" Enter

# The fork is a new session directory holding a lock named after one of this
# pane's processes. Its log is a copy of the original's, which may hold notices
# from earlier forks, followed by Copilot's notice for this one:
#   Forked from <ref>[ before event <id>] as <ref>.
# where a ref is <id>, or "<name>" (<id>) for a named session.
source="($uuid)\\)? (before event|as) "
tmux display-message -d 0 "fork: forking…"
original="" fork=""
for _ in $(seq 120); do
  sleep 0.5
  while IFS= read -r dir; do
    [ -z "${existing[${dir##*/}]:-}" ] || continue
    for pid in "${pids[@]}"; do
      [ -e "$dir/inuse.$pid.lock" ] || continue
      message=$(grep -F '"infoType":"fork","message":"Forked from ' "$dir/events.jsonl" 2>/dev/null | tail -n 1 || true)
      [ -n "$message" ] || continue
      [[ $message =~ $source ]] && original=${BASH_REMATCH[1]}
      fork=${dir##*/}
      break 3
    done
  done < <(find "$state_dir" -mindepth 1 -maxdepth 1 -type d -newer "$marker")
done
tmux display-message -d 1 ""
[ -n "$fork" ] || fail "Copilot didn't fork within a minute"
[ -n "$original" ] || fail "can't tell which session $fork was forked from"

# Copilot writes the fork before it finishes switching to it, and a /resume
# typed during the switch is lost: wait for the switch, then check that the
# pane went back. If it didn't, the split gets the original instead.
for _ in $(seq 40); do
  shows "$fork" && break
  sleep 0.5
done
other=$fork
for _ in 1 2 3; do
  tmux send-keys -t "$pane" -l "/resume $original"
  sleep 0.5
  tmux send-keys -t "$pane" Enter
  for _ in $(seq 20); do
    sleep 0.5
    if shows "$original"; then
      other=""
      break 2
    fi
  done
done
if [ -n "$other" ]; then
  note "the pane stayed on $fork"
  other=$original
else
  other=$fork
fi

command="env -u TMUX$(printf ' %q' "${args[@]}") --resume=$other"
split=$(tmux split-window -h -t "$pane" -c "#{pane_current_path}" -P -F '#{pane_id}')
tmux send-keys -t "$split" -l "$command"
tmux send-keys -t "$split" Enter

# Startup can take a while (plugins, MCP servers).
for _ in $(seq 360); do
  sleep 0.25
  text=$(screen "$split")
  if [[ $text == *Sessioninuse*Resumeanyway* ]]; then
    tmux send-keys -t "$split" Enter
    note "forked $original into $fork; the split shows $other"
    exit 0
  fi
done
note "forked $original into $fork; no Session in use prompt to accept"
