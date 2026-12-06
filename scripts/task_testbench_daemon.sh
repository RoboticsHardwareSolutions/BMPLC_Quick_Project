#!/usr/bin/env bash
# io_hub daemon lifecycle for Taskfile.yml's testbench:up / testbench:down: start the project's
# build of the daemon once, detached (-d, pidfile + log), for every pytest session that follows
# -- pytest's io_hub_daemon fixture (root conftest.py) reuses a running daemon instead of
# spawning its own, so the stand's serial port is opened once per test:matrix / CI job rather
# than once per session.
#
# usage: task_testbench_daemon.sh up|down [BIN PIDFILE LOG CONFIG]
#   BIN      the daemon binary as built by `task testbench:build` (testbench/io_hub/build)
#   PIDFILE  written by the daemon itself right after daemonizing, removed on clean shutdown
#   LOG      its --log-file: -d mode logs only state changes there (startup, poll errors and
#            reconnects, shutdown), so a tail of it is the daemon's whole story
#   CONFIG   testbench.toml; a running daemon is restarted when it or BIN is newer than PIDFILE
# PLC_TYPE, when set to a desk board (no testbench.toml entry -- nothing on the stand to
# drive), makes `up` a no-op: the same distinction task_resolve_jlink_serial.sh makes.
set -euo pipefail

action="${1:?usage: task_testbench_daemon.sh up|down [BIN PIDFILE LOG CONFIG]}"
BIN="${2:-testbench/io_hub/build/testbench}"
PIDFILE="${3:-/tmp/testbench.pid}"
LOG="${4:-/tmp/testbench.log}"
CONFIG="${5:-testbench/testbench.toml}"

# Every live daemon, however it was started -- this script, pytest's io_hub_daemon fixture,
# by hand. By process name, never by a pidfile's pid: a daemon that died before its clean
# shutdown leaves its pidfile behind, and the system may have handed that pid to something
# else since. The one-shot CLI invocations (--status, --read) carry the same process name but
# never run concurrently with this.
stop_all() {
    pkill -x testbench 2>/dev/null || true
    for _ in $(seq 1 50); do
        pgrep -x testbench >/dev/null 2>&1 || break
        sleep 0.1
    done
    pkill -9 -x testbench 2>/dev/null || true
    rm -f "$PIDFILE"
}

# The daemon answers --status, but the CLI loads --config before anything else: without it
# every probe dies on "failed to load config 'testbench.toml'" before reaching the daemon.
probe() { "$BIN" --config "$CONFIG" --status; }

case "$action" in
    up)
        if [ -n "${PLC_TYPE:-}" ] && ! scripts/task_resolve_jlink_serial.sh "$PLC_TYPE" >/dev/null 2>&1; then
            echo "--- $PLC_TYPE: desk board, no io_hub daemon to start ---"
            exit 0
        fi
        if probe >/dev/null 2>&1; then
            if [ -f "$PIDFILE" ] && { [ "$BIN" -nt "$PIDFILE" ] || [ "$CONFIG" -nt "$PIDFILE" ]; }; then
                echo "--- testbench daemon: binary or $CONFIG changed since it started, restarting it ---"
                stop_all
            else
                echo "--- testbench daemon already running, reusing it ($(probe 2>/dev/null)) ---"
                exit 0
            fi
        fi
        echo "--- starting testbench daemon: $BIN (log: $LOG) ---"
        # -d returns as soon as the first parent forks: a later failure (port busy, no adapter
        # at usb_location) only shows up as "never answered" plus the log.
        "$BIN" --config "$CONFIG" --no-http -d --pidfile "$PIDFILE" --log-file "$LOG"
        for _ in $(seq 1 100); do
            if probe >/dev/null 2>&1; then
                exit 0
            fi
            sleep 0.1
        done
        echo "testbench daemon did not answer --status within 10s, last log lines:"
        tail -n 5 "$LOG"
        exit 1
        ;;
    down)
        if pgrep -x testbench >/dev/null 2>&1; then
            stop_all
            echo "--- testbench daemon stopped ---"
        else
            rm -f "$PIDFILE"
            echo "--- no testbench daemon running ---"
        fi
        ;;
    *)
        echo "task_testbench_daemon.sh: unknown action '$action'" >&2
        exit 2
        ;;
esac
