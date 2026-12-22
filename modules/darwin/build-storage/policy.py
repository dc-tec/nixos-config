"""Per-user admission and Go cache maintenance for the Mac data volume."""

import argparse
import fcntl
import json
import os
import pwd
import re
import secrets
import signal
import stat
import subprocess
import sys
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

GIB = 1 << 30
DEFER = 75


class Unsafe(Exception):
    """Only fixed, non-sensitive messages may reach the log."""


def directory(path):
    info = path.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o022
        or path.resolve(strict=True) != path
    ):
        raise Unsafe("unsafe-directory")


def lock(fd):
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


@contextmanager
def admission(state):
    # Hold the directory lock through admission and publication, or a full sweep.
    fd = os.open(state, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        yield fd if lock(fd) else None
    finally:
        os.close(fd)


def active_jobs(state):
    jobs = []
    for path in state.iterdir():
        if not re.fullmatch(r"job-[0-9a-f]{16}", path.name):
            continue
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as file:
            info = os.fstat(file.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
            ):
                raise Unsafe("unsafe-lease")
            if lock(file):
                # The last holder exited, even if the wrapper was killed.
                path.unlink()
            else:
                jobs.append(json.load(file))
    return jobs


def assess(free, jobs, request):
    projected = free - sum(job["expected"] for job in [*jobs, request])
    floor = max(job["reserve"] for job in [*jobs, request])
    if projected < 15 * GIB:
        reason = "stop"
    elif projected < floor:
        reason = "reserved"
    elif request["heavy"] and projected < 25 * GIB:
        reason = "defer-heavy"
    elif request["heavy"] and any(
        job["heavy"] and (job["constrained"] or projected < 40 * GIB) for job in jobs
    ):
        reason = "heavy-busy"
    else:
        reason = "constrained" if projected < 40 * GIB else "normal"
    return reason, projected


def run_command(command, lease):
    # A separate group lets a cancellation reach the entire noninteractive job.
    # A terminal reader must stay in the foreground process group.
    group = not os.isatty(0)
    pending = []
    child = None

    def forward(signum, _frame):
        if child is None:
            pending.append(signum)
            return
        try:
            os.kill(-child.pid if group else child.pid, signum)
        except ProcessLookupError:
            pass

    previous = {
        sig: signal.signal(sig, forward) for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
    }
    try:
        with subprocess.Popen(
            command, pass_fds=(lease.fileno(),), process_group=0 if group else None
        ) as child:
            for sig in pending:
                forward(sig, None)
            code = child.wait()
            return code if code >= 0 else 128 - code
    except FileNotFoundError:
        print("command not found", file=sys.stderr)
        return 127
    except PermissionError:
        print("cannot execute command", file=sys.stderr)
        return 126
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def disk(state, args):
    parser = argparse.ArgumentParser(prog="build-disk", allow_abbrev=False)
    parser.add_argument("action", choices=["check", "run"])
    parser.add_argument("--kind", choices=["light", "heavy"], required=True)
    parser.add_argument("--expected-gib", type=int, required=True)
    parser.add_argument("--reserve-gib", type=int, default=0)
    split = args.index("--") if "--" in args else len(args)
    opts = parser.parse_args(args[:split])
    command = args[split + 1 :]
    if opts.expected_gib <= 0 or opts.reserve_gib < 0:
        parser.error("expected growth must be positive and the reserve nonnegative")
    if (opts.action == "run") != bool(command) or (opts.action == "check" and split < len(args)):
        parser.error("only run requires -- command [args...]")

    request = {
        "heavy": opts.kind == "heavy",
        "expected": opts.expected_gib * GIB,
        "reserve": opts.reserve_gib * GIB,
    }
    with admission(state) as gate:
        if gate is None:
            print("busy", file=sys.stderr)
            return DEFER
        jobs = active_jobs(state)
        fs = os.statvfs(state)
        free = fs.f_bavail * fs.f_frsize
        reason, projected = assess(free, jobs, request)
        print(
            f"{reason} free={free / GIB:.2f}GiB projected={projected / GIB:.2f}GiB "
            f"free_bytes={free} projected_bytes={projected} active={len(jobs)}",
            file=sys.stderr,
            flush=True,
        )
        if reason not in ("normal", "constrained"):
            return DEFER
        if not command:
            return 0
        request["constrained"] = reason == "constrained"
        path = state / f"job-{secrets.token_hex(8)}"
        lease = os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w")
        if not lock(lease):
            raise Unsafe("lease-lock")
        json.dump(request, lease)
        lease.flush()

    # Keep the lease in the supervisor and foreground command across signals.
    with lease:
        return run_command(command, lease)


def building():
    result = subprocess.check_output(["/bin/ps", "-axo", "comm="], text=True)
    if not result.strip():
        raise Unsafe("process-list-unavailable")
    tools = {"go", "compile", "link", "asm", "cgo", "golangci-lint", "gocachetrim"}
    names = (Path(line.strip()).name for line in result.splitlines())
    return any(name in tools or re.fullmatch(r"go1(?:[.]\d+)+", name) for name in names)


def cache_size(home, settings):
    root = home / "Library/Caches/go-build"
    env = json.loads(
        subprocess.check_output(
            [settings["go"], "env", "-json", "GOCACHE", "GOCACHEPROG", "GOMODCACHE"],
            cwd=home,
            env={**os.environ, "GOTOOLCHAIN": "local"},
            stderr=subprocess.DEVNULL,
        )
    )
    if (
        env["GOCACHEPROG"]
        or env["GOCACHE"] != str(root)
        or env["GOMODCACHE"] != str(home / "go/pkg/mod")
    ):
        raise Unsafe("unsupported-go-cache")
    directory(root.parent)
    directory(root)
    if not stat.S_ISREG((root / "README").lstat().st_mode):
        raise Unsafe("unsafe-marker")
    with (root / "README").open("rb") as marker:
        if (
            marker.readline(128).rstrip()
            != b"This directory holds cached build artifacts from the Go build system."
        ):
            raise Unsafe("unknown-cache")

    # Match the pinned trimmer's allocated metric. Never traverse fuzz/.
    total = 0
    for shard in root.iterdir():
        if not re.fullmatch("[0-9a-f]{2}", shard.name.lower()):
            continue
        if shard.name != shard.name.lower():
            raise Unsafe("unsupported-shard")
        directory(shard)
        for entry in shard.iterdir():
            if not re.fullmatch("[0-9a-f]{64}-[ad]", entry.name):
                continue
            info = entry.lstat()
            total += info.st_blocks * 512
            if stat.S_ISDIR(info.st_mode) and entry.name.endswith("-d"):
                directory(entry)
                for exe in entry.iterdir():
                    child = exe.lstat()
                    if not stat.S_ISREG(child.st_mode):
                        raise Unsafe("unsupported-executable")
                    total += child.st_blocks * 512
            elif not stat.S_ISREG(info.st_mode):
                raise Unsafe("unsupported-entry")
    return root, total


def sweep(home, state, settings, action):
    with admission(state) as gate:
        if gate is None:
            return DEFER, "busy"
        if active_jobs(state):
            return DEFER, "managed-build"
        if building():
            return DEFER, "visible-build"
        root, size = cache_size(home, settings)
        summary = f"allocated_bytes={size}"
        if size < settings["highWatermarkGiB"] * GIB:
            return 0, f"{summary} below-trigger"
        if building():
            return DEFER, f"{summary} visible-build"
        dry = action == "status" or settings["dryRun"]
        command = [
            settings["trim"],
            "-cache",
            str(root),
            "-max-age",
            "0",
            "-max-size",
            f"{settings['targetSizeGiB']}G",
            "-min-age",
            f"{settings['minimumAgeHours']}h",
            "-workers",
            "2",
        ]
        if dry:
            command.append("-dry-run")
        result = subprocess.run(
            command, check=False, capture_output=True, text=True, pass_fds=(gate,)
        )
        if result.returncode:
            return 1, f"{summary} trim-failed"
        if "skipped: a different trim is running" in result.stderr:
            return DEFER, f"{summary} trimmer-busy"
        # Only retain numeric fields. The upstream log also includes paths.
        match = re.search(r"evicted=(\d+) evicted_size=([0-9.]+[KMGTi]*B) ", result.stderr)
        if not match:
            return 1, f"{summary} missing-summary"
        mode = "would-evict" if dry else "evicted"
        return 0, f"{summary} {mode}={match[1]} size={match[2]}"


def report(state, message):
    # One private bounded log. Concurrent skipped sweeps also record their result.
    fd = os.open(state / "cache.log", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+b") as log:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise Unsafe("unsafe-log")
        fcntl.flock(log, fcntl.LOCK_EX)
        log.seek(max(0, os.fstat(fd).st_size - 128 * 1024))
        lines = log.readlines()[-671:]
        log.seek(0)
        log.writelines(lines)
        log.write(f"{datetime.now(UTC).isoformat()} {message}\n".encode())
        log.truncate()


def main(home, settings, tool, args):
    directory(home)
    directory(home / "Library")
    state = home / "Library/build-storage"
    state.mkdir(mode=0o700, exist_ok=True)
    directory(state)
    if state.stat().st_mode & 0o077:
        raise Unsafe("unsafe-state")
    if tool == "build-disk":
        return disk(state, args)
    parser = argparse.ArgumentParser(prog="go-cache-policy")
    parser.add_argument("action", choices=["status", "trim"])
    action = parser.parse_args(args).action
    try:
        code, message = sweep(home, state, settings, action)
    except Unsafe as error:
        code, message = 1, str(error)
    except (OSError, ValueError, subprocess.SubprocessError):
        code, message = 1, "cache-check-failed"
    report(state, f"{action} {message}")
    print(message)
    return code


if __name__ == "__main__":
    try:
        user_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        sys.exit(
            main(user_home, json.loads(Path(sys.argv[1]).read_text()), sys.argv[2], sys.argv[3:])
        )
    except (Unsafe, OSError, ValueError, KeyError, subprocess.SubprocessError):
        sys.exit("build storage check failed")
