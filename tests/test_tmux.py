import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest


MANAGED = os.environ.get("DOTFILES_TMUX_CONFIG")


@unittest.skipUnless(MANAGED, "DOTFILES_TMUX_CONFIG must name the rendered config (nix flake check sets it)")
class RenderedOrderTests(unittest.TestCase):
    def test_status_right_is_set_before_continuum_loads(self):
        # continuum appends its autosave hook to status-right when it loads.
        lines = Path(MANAGED).read_text().splitlines()
        continuum = max(i for i, line in enumerate(lines) if "continuum.tmux" in line)
        later = [line for line in lines[continuum:] if re.match(r"^\s*set\S*\s+(-\S+\s+)*status-right\b", line)]
        self.assertEqual(later, [])


@unittest.skipUnless(shutil.which("tmux") and MANAGED, "tmux and DOTFILES_TMUX_CONFIG are required")
class TmuxTests(unittest.TestCase):
    def test_managed_config(self):
        source = Path(MANAGED)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            socket = root / "socket"
            config = root / "tmux.conf"
            # Plugin launchers are excluded so tests cannot restore real sessions.
            config.write_text(re.sub(r"(?m)^\s*run(?:-shell)?\s+.*$", "", source.read_text()))
            env = {
                **os.environ, "HOME": str(root), "TMUX": "",
                "XDG_CONFIG_HOME": str(root / ".config"),
                "XDG_DATA_HOME": str(root / ".local/share"),
                "XDG_STATE_HOME": str(root / ".local/state"),
            }

            def tmux(*args):
                return subprocess.run(
                    ["tmux", "-S", str(socket), *args], env=env,
                    text=True, capture_output=True, check=True,
                ).stdout.strip()

            try:
                tmux("-f", str(config), "new-session", "-d", "-s", "dev", "sleep 60")
                expected = {
                    "prefix": "C-a", "mouse": "on", "history-limit": "50000",
                    "escape-time": "10", "status-position": "top",
                    "set-clipboard": "on", "allow-passthrough": "on",
                    "detach-on-destroy": "off",
                    "status-style": "bg=default,fg=#cdd6f4",
                }
                for option, value in expected.items():
                    self.assertEqual(tmux("show-options", "-gv", option), value)
                self.assertEqual(tmux("show-options", "-sv", "extended-keys"), "always")
                self.assertEqual(
                    tmux("show-options", "-sv", "extended-keys-format"), "csi-u"
                )
                tmux("source-file", str(config))
                terminal_features = tmux(
                    "show-options", "-sv", "terminal-features"
                ).splitlines()
                self.assertEqual(
                    terminal_features.count("xterm-ghostty:extkeys"), 1
                )
                root_bindings = tmux("list-keys", "-T", "root")
                self.assertRegex(
                    root_bindings,
                    r"(?m)^bind-key\s+-T root S-Enter\s+send-keys Escape Enter$",
                )
                self.assertEqual(len(tmux("list-panes", "-t", "dev").splitlines()), 1)
                self.assertEqual(tmux("show-hooks", "-g", "session-created"), "session-created")
                bindings = {}
                for line in tmux("list-keys", "-T", "prefix").splitlines():
                    words = shlex.split(line)
                    table = words.index("-T")
                    bindings[words[table + 2]] = words[table + 3:]
                self.assertIn("confirm-before", bindings["&"])
                self.assertEqual(
                    bindings["x"],
                    ["confirm-before", "-p", "kill-pane #P? (y/n)", "kill-pane"],
                )
                self.assertEqual(bindings["X"], ["kill-pane"])
                self.assertNotIn("split-window", bindings.get("D", []))
                self.assertEqual(
                    bindings["c"], ["new-window", "-c", "#{pane_current_path}"]
                )
                self.assertEqual(bindings["C-l"], ["send-keys", "C-l"])
                for key in ("s", "f"):
                    self.assertIn("display-popup", bindings[key])
                    switcher = bindings[key][-1]
                    self.assertTrue(os.access(switcher, os.X_OK), switcher)
                self.assertIn("display-popup", bindings["g"])
                self.assertTrue(bindings["g"][-1].endswith("/bin/lazygit"), bindings["g"])
                self.assertIn("if-shell", bindings["`"])
                self.assertRegex(" ".join(bindings["`"]), r"new-session -A -s scratch")
            finally:
                subprocess.run(["tmux", "-S", str(socket), "kill-server"], env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@unittest.skipUnless(shutil.which("tmux") and shutil.which("bash") and MANAGED, "tmux, bash and DOTFILES_TMUX_CONFIG are required")
class NavigatorTests(unittest.TestCase):
    def test_ctrl_hjkl_reach_neovim_over_ssh_without_running_its_title(self):
        source = Path(MANAGED).read_text()
        navigator = re.search(r"(?m)^\s*run(?:-shell)?\s+(\S*vim-tmux-navigator\.tmux)\s*$", source).group(1)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            socket = root / "socket"
            config = root / "tmux.conf"
            # No plugin launcher runs, so nothing restores or saves real sessions.
            config.write_text(re.sub(r"(?m)^\s*run(?:-shell)?\s+.*$", "", source))
            env = {**os.environ, "HOME": str(root), "TMUX": ""}

            def tmux(*args):
                return subprocess.run(["tmux", "-S", str(socket), *args], env=env,
                                      text=True, capture_output=True, check=True).stdout.strip()

            try:
                tmux("-f", str(config), "new-session", "-d", "-s", "dev", "sleep 60")
                # Bash runs the plugin because its /usr/bin/env shebang fails in the build sandbox.
                subprocess.run([shutil.which("bash"), navigator], env={**env, "TMUX": f"{socket},0,0"},
                               check=True)
                binding = next(line for line in tmux("list-keys", "-T", "root").splitlines()
                               if re.match(r"bind-key\s+-T root C-h\s", line))
                words = shlex.split(binding)
                check = words[words.index("if-shell") + 1]
                self.assertEqual(words[-2:], ["send-keys 'C-h'", "select-pane -L"])

                def passes_through(title):
                    tmux("select-pane", "-t", "dev", "-T", title)
                    expanded = tmux("display-message", "-p", "-t", "dev", check)
                    return subprocess.run(["sh", "-c", expanded], cwd=root, env=env).returncode == 0

                self.assertTrue(passes_through("init.lua (~/src) - Nvim"))
                self.assertFalse(passes_through("C:\\Windows\\system32\\conhost.exe"))
                self.assertFalse(passes_through("x\"; touch pwned; \"' ; touch pwned ; ' - Nvim-not"))
                self.assertFalse((root / "pwned").exists())
            finally:
                subprocess.run(["tmux", "-S", str(socket), "kill-server"], env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@unittest.skipUnless(shutil.which("tmux") and MANAGED, "tmux and DOTFILES_TMUX_CONFIG are required")
class CopilotResumeTests(unittest.TestCase):
    def test_save_hook_pins_copilot_panes_to_their_sessions(self):
        text = Path(MANAGED).read_text()
        hook = re.search(r"@resurrect-hook-post-save-layout '([^']+)'", text).group(1)
        self.assertIn("""@resurrect-processes '"~copilot.*--resume="'""", text)
        flagged, locked, stale = (f"{n}{n * 7}-{n * 4}-{n * 4}-{n * 4}-{n * 12}" for n in "abc")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            socket = root / "socket"
            copilot = root / "bin" / "copilot"
            copilot.parent.mkdir()
            copilot.write_text('#!/bin/sh\ntouch "$HOME/started.$$"\nsleep 60 &\ntrap \'kill $!\' EXIT HUP TERM\nwait\n')
            copilot.chmod(0o755)
            env = {**os.environ, "HOME": str(root), "TMUX": f"{socket},0,0"}

            def tmux(*args):
                return subprocess.run(["tmux", "-S", str(socket), *args], env=env,
                                      text=True, capture_output=True, check=True).stdout.strip()

            try:
                tmux("-f", "/dev/null", "new-session", "-d", "-s", "dev", "-x", "80", "-y", "24",
                     f"{copilot} --yolo --new-session-id {flagged}")
                # A /resume switch leaves stale flags; the lock names the live session.
                tmux("new-window", "-d", "-t", "dev:", f"{copilot} --yolo --resume={stale}")
                tmux("new-window", "-d", "-t", "dev:", "sleep 60")
                panes = [line.split("\t") for line in tmux(
                    "list-panes", "-a", "-F", "#{session_name}\t#{window_index}\t#{pane_index}\t#{pane_pid}"
                ).splitlines()]
                lock = root / ".copilot/session-state" / locked / f"inuse.{panes[1][3]}.lock"
                lock.parent.mkdir(parents=True)
                lock.touch()
                for _ in range(50):
                    if len(list(root.glob("started.*"))) >= 2:
                        break
                    time.sleep(0.1)

                saved = [
                    "agency copilot --yolo --model m --resume=x",
                    "node /opt/homebrew/bin/copilot --yolo -r",
                    "sleep 60",
                ]
                save = root / "save.txt"
                prefix = lambda p: "\t".join(["pane", p[0], p[1], "1", ":*", p[2], "t", ":/tmp", "1", "x"])
                save.write_text("".join(f"{prefix(p)}\t:{c}\n" for p, c in zip(panes, saved)) + "state\tdev\t\n")
                subprocess.run([hook, str(save)], env=env, check=True)

                self.assertEqual(save.read_text().splitlines(), [
                    f"{prefix(panes[0])}\t:env -u TMUX agency copilot --yolo --model m --resume={flagged}",
                    f"{prefix(panes[1])}\t:_dotfiles_copilot --yolo --resume={locked}",
                    f"{prefix(panes[2])}\t:sleep 60",
                    "state\tdev\t",
                ])
            finally:
                subprocess.run(["tmux", "-S", str(socket), "kill-server"], env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@unittest.skipUnless(shutil.which("tmux") and shutil.which("bash") and MANAGED, "tmux, bash and DOTFILES_TMUX_CONFIG are required")
class AgentStatusTests(unittest.TestCase):
    def test_windows_badge_the_state_of_their_copilot_agents(self):
        text = Path(MANAGED).read_text()
        script = re.search(r"#\((/\S+/tmux-agent-status) status\)", text).group(1)
        self.assertIn(f"set-hook -g session-window-changed 'run-shell -b {script}'", text)
        window_format = re.search(r"(?m)^\s*setw -g window-status-format '(.*)'$", text).group(1)
        event = lambda kind, extra="": f'{{"type":"{kind}","data":{{{extra}}}}}'
        working = [event("user.message"), event("assistant.turn_start")]
        background = lambda shell: event("tool.execution_complete",
                                         f'"result":{{"content":"<command started in background with shellId: {shell}>"}}')
        finished = [event("assistant.turn_end"), event("session.usage_checkpoint")]
        logs = {
            "working": working,
            "working2": working,
            "input": [event("assistant.turn_start"), event("tool.execution_start", '"toolName":"ask_user"')],
            # Finished turns, but one still waits on a background shell.
            "waiting": [background("build"), *finished],
            # Ends with a compaction Copilot ran after the turn finished.
            "idle": [background("tests"), *finished,
                     event("system.notification", '"kind":{"type":"shell_completed","shellId":"tests"}'), *finished,
                     event("session.compaction_start"), event("session.compaction_complete")],
            # Rewound with /undo, logged after an empty user message, then compacted.
            "rewound": [*finished, event("user.message", '"content":""'),
                        event("session.info", '"infoType":"rewind"'),
                        event("session.compaction_start"), event("session.compaction_complete")],
            # Finished long ago; only Copilot's hourly notice has been appended since.
            "noticed": ['{"type":"session.usage_checkpoint","data":{},"timestamp":"2000-01-01T00:00:00.000Z"}',
                        '{"type":"session.info","data":{"infoType":"managed_plugins"},"timestamp":"2099-01-01T00:00:00.000Z"}'],
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            socket = root / "socket"
            state = root / ".copilot/session-state"
            env = {**os.environ, "HOME": str(root), "TMUX": f"{socket},0,0"}
            env.pop("COPILOT_HOME", None)

            def tmux(*args):
                return subprocess.run(["tmux", "-S", str(socket), *args], env=env,
                                      text=True, capture_output=True, check=True).stdout.strip()

            def agent(name, *where):
                session = state / name
                session.mkdir(parents=True)
                (session / "events.jsonl").write_text("\n".join(logs[name]) + "\n")
                # Holds the session open the way Copilot does, in a process named copilot.
                hold = f'"{session}/inuse.$$.hold"'
                return tmux(*where, "-d", "-P", "-F", "#{window_id}", "bash", "-c",
                            f"touch {hold}; exec 3<{hold}; exec -a copilot bash -c 'sleep 60; :'")

            try:
                tmux("-f", "/dev/null", "new-session", "-d", "-s", "dev", "-x", "80", "-y", "24", "sleep 60")
                tmux("setw", "-g", "window-status-format", window_format)
                windows = {name: agent(name, "new-window", "-t", "dev:") for name in ("working", "input", "waiting", "idle", "rewound", "noticed")}
                agent("working2", "split-window", "-t", windows["working"])

                def badges():
                    subprocess.run([script], env=env, check=True)
                    return {name: tmux("show", "-wqv", "-t", window, "@agent") for name, window in windows.items()}

                expected = {"working": "working", "input": "input", "waiting": "working", "idle": "", "rewound": "",
                            "noticed": ""}
                for _ in range(50):
                    if badges() == expected:
                        break
                    time.sleep(0.1)
                self.assertEqual(badges(), expected)
                # The status line needs a line of output or tmux keeps showing
                # "not ready"; the window-switch hook must print nothing.
                run = lambda *args: subprocess.run([script, *args], env=env, check=True,
                                                   capture_output=True, text=True).stdout
                self.assertEqual((run("status"), run()), ("\n", ""))
                self.assertEqual(tmux("display", "-p", "-t", windows["input"], "#{@agent_session}"), "input")
                status = lambda name: tmux("display", "-p", "-t", windows[name], "#{E:window-status-format}")
                self.assertIn("?", status("input"))
                # Several agents in one window show a count per state.
                self.assertEqual(tmux("show", "-wqv", "-t", windows["working"], "@agent_working"), "2")
                self.assertIn("●2", status("working"))
                # The status bar sums every agent on the server.
                summary = re.search(r"(?m)^\s*set -g status-right '#\(\S+ status\)(.*?)#\[fg=#f9e2af\]#\{\?window_zoomed", text).group(1)
                tmux("set", "-g", "status-right", summary)
                self.assertEqual(re.sub(r"#\[[^]]*\]", "", tmux("display", "-p", "#{E:status-right}")),
                                 "agents ?1 ●3 ○3 │")

                # Finishing after the window was last viewed shows as done, but
                # a later session.info notice alone doesn't.
                later = time.time() + 60
                for name in ("idle", "noticed"):
                    os.utime(state / name / "events.jsonl", (later, later))
                self.assertEqual(badges()["idle"], "done")
                self.assertIn("✓", status("idle"))
                self.assertEqual(badges()["noticed"], "")
            finally:
                subprocess.run(["tmux", "-S", str(socket), "kill-server"], env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@unittest.skipUnless(shutil.which("tmux") and MANAGED, "tmux and DOTFILES_TMUX_CONFIG are required")
class AgentJumpTests(unittest.TestCase):
    def test_jumps_to_agents_that_need_you_most_urgent_first(self):
        text = Path(MANAGED).read_text()
        jump = re.search(r'bind a run-shell "(/\S+/tmux-agent-jump) \'#\{client_name\}\'"', text).group(1)
        with tempfile.TemporaryDirectory() as temporary:
            socket = Path(temporary) / "socket"
            env = {**os.environ, "TMUX": f"{socket},0,0"}

            def tmux(*args):
                return subprocess.run(["tmux", "-S", str(socket), *args], env=env,
                                      text=True, capture_output=True, check=True).stdout.strip()

            try:
                tmux("-f", "/dev/null", "new-session", "-d", "-s", "dev", "-x", "80", "-y", "24", "sleep 60")
                panes = [tmux("display", "-p", "#{pane_id}")]
                for _ in range(3):
                    panes.append(tmux("new-window", "-d", "-P", "-F", "#{pane_id}", "-t", "dev:", "sleep 60"))
                for pane, state in zip(panes, ["working", "done", "input", "error"]):
                    tmux("set", "-p", "-t", pane, "@agent_state", state)

                visited = []
                for _ in range(4):
                    subprocess.run([jump], env=env, check=True)
                    visited.append(tmux("display", "-p", "#{pane_id}"))
                self.assertEqual(visited, [panes[2], panes[3], panes[1], panes[2]])

                for pane in panes[1:]:
                    tmux("set", "-p", "-t", pane, "@agent_state", "working")
                tmux("set", "-pu", "-t", panes[3], "@agent_state")
                visited = []
                for _ in range(3):
                    subprocess.run([jump], env=env, check=True)
                    visited.append(tmux("display", "-p", "#{pane_id}"))
                self.assertEqual(visited, [panes[0], panes[1], panes[2]])
            finally:
                subprocess.run(["tmux", "-S", str(socket), "kill-server"], env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@unittest.skipUnless(shutil.which("tmux") and MANAGED, "tmux and DOTFILES_TMUX_CONFIG are required")
class AgentForkTests(unittest.TestCase):
    def test_forks_into_a_split_that_resumes_the_fork_with_the_same_flags(self):
        text = Path(MANAGED).read_text()
        fork = re.search(r'bind b run-shell -b "(/\S+/tmux-agent-fork) \'#\{pane_id\}\'"', text).group(1)
        original, forked = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            socket, log = root / "socket", root / "log"
            state = root / "copilot/session-state"
            state.mkdir(parents=True)
            # Stands in for Copilot CLI: /fork creates the fork's session, held
            # by this process and starting with Copilot's notice, then switches
            # to it, dropping whatever was typed meanwhile. The title and the
            # status line name the session shown, and --resume asks whether to
            # resume anyway.
            notice = lambda message: json.dumps({"type": "session.info", "data": {"infoType": "fork", "message": message}},
                                                separators=(",", ":"))
            # The original's history comes first, with notices from earlier forks.
            earlier = "44444444-4444-4444-8444-444444444444"
            history = root / "history.jsonl"
            history.write_text("\n".join([notice(f"Forked from {earlier} as {original}."),
                                  notice(f'Forked this session into "x" ({earlier}).'),
                                  notice(f'Forked from "Fix it (v2)" ({original}) as "Fix it (v2) (fork)" ({forked}).')]) + "\n")
            (state / original).mkdir()
            (state / original / "workspace.yaml").write_text("name: Fix it (v2)\n")
            copilot = root / "copilot.sh"
            copilot.write_text(f"""
for arg in "$@"; do
  if [ "$arg" = --resume={forked} ]; then
    printf 'Session in use\\n 1. Resume anyway\\n'; read -r; echo "resumed $*" >>{log}
  fi
done
current={original}
# The input box (a rule, the prompt showing a suggested reply in grey, a rule)
# and the status line, with the cursor on the prompt.
draw() {{
  name=$(sed -n 's/^name: //p' {state}/$current/workspace.yaml)
  printf '\\033]2;%s - GitHub Copilot\\007%s\\n❯ \\033[38;2;145;152;161mRun the tests (Tab to insert)\\033[39m\\n%s\\n%s · %s\\033[2A\\r\\033[2C' \\
    "$name" {"─" * 30!r} {"─" * 30!r} "$name" "$current"
}}
while draw; read -r line; do
  echo "$line" >>{log}
  case $line in
    /fork)
      touch {state}/55555555-5555-4555-8555-555555555555/inuse.$$.lock; sleep 1
      mkdir {state}/{forked} && touch {state}/{forked}/inuse.$$.lock
      cp {history} {state}/{forked}/events.jsonl
      echo 'name: Fix it (v2) (fork)' >{state}/{forked}/workspace.yaml
      sleep 1
      while read -r -t 0.2 lost; do echo "lost $lost" >>{log}; done
      current={forked} ;;
    "/resume "*) current=${{line#/resume }} ;;
  esac
done
""")
            env = {**os.environ, "TMUX": f"{socket},0,0", "LANG": "C.UTF-8",
                   "COPILOT_HOME": str(root / "copilot"), "XDG_STATE_HOME": str(root / "state")}

            def tmux(*args):
                return subprocess.run(["tmux", "-S", str(socket), *args], env=env,
                                      text=True, capture_output=True, check=True).stdout.strip()

            try:
                tmux("-f", "/dev/null", "new-session", "-d", "-s", "dev", "-x", "160", "-y", "24")
                # An earlier fork this process still holds, touched while forking.
                earlier = state / "55555555-5555-4555-8555-555555555555"
                earlier.mkdir()
                (earlier / "events.jsonl").write_text(notice(f"Forked from {original} as {earlier.name}.") + "\n")
                pane = tmux("new-window", "-P", "-F", "#{pane_id}", "-t", "dev:",
                            f"bash {copilot} --yolo --name 'Fix it (v2)' --model m --resume={original}")
                for _ in range(50):
                    if "\u276f" in tmux("capture-pane", "-p", "-t", pane):
                        break
                    time.sleep(0.1)
                subprocess.run([fork, pane], env=env, check=True)
                for _ in range(100):
                    if log.exists() and "resumed" in log.read_text():
                        break
                    time.sleep(0.1)
                self.assertEqual(log.read_text().splitlines(), [
                    "/fork", f"/resume {original}", f"resumed --yolo --model m --resume={forked}"])
                self.assertEqual(tmux("display", "-p", "-t", pane, "#{window_panes}"), "2")
                self.assertEqual(tmux("display", "-p", "-t", pane, "#{pane_title}"), "Fix it (v2) - GitHub Copilot")
            finally:
                subprocess.run(["tmux", "-S", str(socket), "kill-server"], env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def test_refuses_to_fork_over_typed_text_even_with_a_suggestion(self):
        text = Path(MANAGED).read_text()
        fork = re.search(r'bind b run-shell -b "(/\S+/tmux-agent-fork) \'#\{pane_id\}\'"', text).group(1)
        grey = "\033[38;2;145;152;161m"
        # Copilot completes typed text that starts its suggestion, so the box
        # reads the same as an empty one; only the colour differs. A suggestion
        # without its own colour can't be told apart, so it counts as typed.
        boxes = {"typed prefix": f"\u276f Run{grey} the tests (Tab to insert)\033[39m",
                 "no colour": "\u276f Run the tests (Tab to insert)",
                 "typed": "\u276f hello"}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            socket = root / "socket"
            env = {**os.environ, "TMUX": f"{socket},0,0", "LANG": "C.UTF-8",
                   "COPILOT_HOME": str(root / "copilot"), "XDG_STATE_HOME": str(root / "state")}

            def tmux(*args):
                return subprocess.run(["tmux", "-S", str(socket), *args], env=env,
                                      text=True, capture_output=True, check=True).stdout.strip()

            try:
                tmux("-f", "/dev/null", "new-session", "-d", "-s", "dev", "-x", "160", "-y", "24")
                for name, box in boxes.items():
                    screen = root / f"{name}.txt"
                    screen.write_text(f"{'\u2500' * 30}\n{box}\n{'\u2500' * 30}\n")
                    # Named copilot so the script takes it for Copilot CLI.
                    copilot = root / "copilot.sh"
                    copilot.write_text('cat "$1"; sleep 60\n')
                    pane = tmux("new-window", "-P", "-F", "#{pane_id}", "-t", "dev:", f"bash {copilot} '{screen}'")
                    for _ in range(50):
                        if "\u2500" * 30 in tmux("capture-pane", "-p", "-t", pane):
                            break
                        time.sleep(0.1)
                    subprocess.run([fork, pane], env=env, check=True)
                    with self.subTest(name):
                        self.assertIn(f"{pane} failed: clear the prompt first",
                                      (root / "state/tmux/agent-fork.log").read_text())
            finally:
                subprocess.run(["tmux", "-S", str(socket), "kill-server"], env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


@unittest.skipUnless(shutil.which("tmux") and MANAGED, "tmux and DOTFILES_TMUX_CONFIG are required")
class AgentDashboardTests(unittest.TestCase):
    def test_lists_live_agents_most_urgent_first_with_what_they_are_doing(self):
        text = Path(MANAGED).read_text()
        dashboard = re.search(r"bind A display-popup .* \"(/\S+/tmux-agent-dashboard) '#\{client_name\}'\"", text).group(1)
        event = lambda kind, data: json.dumps({"type": kind, "timestamp": "2026-01-01T00:00:00.000Z", "data": data})
        logs = {
            "busy": [event("user.message", {"content": "build it"}),
                     event("tool.execution_start", {"toolName": "bash", "toolTitle": "Running command",
                                                    "arguments": {"description": "Run the tests"}})],
            "asking": [event("user.message", {"content": "plan it"}),
                       event("tool.execution_start", {"toolName": "ask_user",
                                                      "arguments": {"message": "Which database?"}})],
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            socket = root / "socket"
            env = {**os.environ, "HOME": str(root), "TMUX": f"{socket},0,0"}
            env.pop("COPILOT_HOME", None)

            def tmux(*args):
                return subprocess.run(["tmux", "-S", str(socket), *args], env=env,
                                      text=True, capture_output=True, check=True).stdout.strip()

            try:
                tmux("-f", "/dev/null", "new-session", "-d", "-s", "dev", "-x", "80", "-y", "24", "sleep 60")
                for sid, state in [("busy", "working"), ("asking", "input")]:
                    session = root / ".copilot/session-state" / sid
                    session.mkdir(parents=True)
                    (session / "events.jsonl").write_text("\n".join(logs[sid]) + "\n")
                    (session / "workspace.yaml").write_text(f"id: {sid}\nname: {sid.title()} agent\n")
                    pane = tmux("new-window", "-d", "-P", "-F", "#{pane_id}", "-t", "dev:", "sleep 60")
                    tmux("set", "-p", "-t", pane, "@agent_state", state, ";",
                         "set", "-p", "-t", pane, "@agent_session", sid)
                rows = subprocess.run([dashboard, "--list"], env=env, text=True,
                                      capture_output=True, check=True).stdout
                rows = [re.sub(r"\x1b\[[0-9;]*m", "", row) for row in rows.splitlines()]
                self.assertEqual(len(rows), 2)
                self.assertRegex(rows[0], r"\? needs you +Asking agent .*asks: Which database\?")
                self.assertRegex(rows[1], r"● working +Busy agent .*Running command: Run the tests")
            finally:
                subprocess.run(["tmux", "-S", str(socket), "kill-server"], env=env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
