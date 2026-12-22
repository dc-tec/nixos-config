# Maintenance tasks

## System generations

List system generations and remove obsolete generations with:

```console
nix-env --profile /nix/var/nix/profiles/system --list-generations
nh clean --all
```

Retain a working rollback generation during system updates.

## Mac development storage

Go builds share `~/Library/Caches/go-build` and `~/go/pkg/mod` across worktrees
and development shells. Set `GOCACHE` or `GOMODCACHE` per run only when a test
requires an isolated cache. Remove that cache after a successful test and retain
the test result. Keep the shared caches warm for normal development.

### Admit a local build

Use the same `build-disk` command in T3 Code and the terminal. Estimate peak
additional disk use, including temporary files, new cache entries, and build
output. Round up to a positive whole number of GiB. Classify large test
matrices, race builds, and container builds as `heavy`.

```console
build-disk check --kind heavy --expected-gib 8 --reserve-gib 40
build-disk run --kind heavy --expected-gib 8 --reserve-gib 40 -- go test -race ./...
build-disk run --kind light --expected-gib 1 -- go test ./internal/config/...
```

`check` reports a point-in-time decision. Use `run` for the actual foreground
command. It repeats the check and reserves the budget under a per-user lock
shared by all worktrees. It reads available bytes on the home volume and
subtracts the full estimates for the new job and all active managed jobs.
This conservative calculation can count space already used by an active job
twice. Decisions use exact bytes. The GiB display rounds to two decimals.

| Projected free space | Admission |
| --- | --- |
| At least 40 GiB | Allow concurrent jobs. |
| 25 GiB to less than 40 GiB | Admit one heavy job at a time. |
| 15 GiB to less than 25 GiB | Admit only light jobs. |
| Less than 15 GiB | Stop new managed builds and investigate disk usage. |

A heavy job admitted under constrained space keeps its exclusive heavy slot
until it exits. `--reserve-gib` adds an absolute recovery floor. With no other
jobs, an 8 GiB estimate and a 40 GiB floor require at least 48 GiB free.
The highest requested floor applies while its job runs. Omitting the option
leaves the table and active reservations in force. A standalone check holds
no reservation. These checks cannot limit unrelated writes or actual job growth.

A busy lock or a policy deferral returns 75 before launch. Review stderr and
retry after conditions change. After launch the wrapper passes through the
command's exit status, including 75, and returns 128 plus the signal number
for signal termination. It leaves stdout to the command. Do not daemonize
jobs. The wrapper does not dispatch work to Chad or intercept unwrapped builds.

### Observe and enable Go cache eviction

With Go development enabled, Home Manager installs the per-user launchd agent
`org.nix-community.home.go-cache-policy`. It runs `go-cache-policy trim` every
30 minutes. **The default is dry-run mode.** After activating a reviewed Darwin
generation, check the policy and its private log.

```console
go-cache-policy status
go-cache-policy trim
tail -n 20 ~/Library/build-storage/cache.log
```

`status` always previews changes. Manual and scheduled `trim` use the same Nix
setting. At 20 GiB of allocated Go build entries, the pinned
[gocachetrim](https://github.com/dotwaffle/gocachetrim/tree/4058752bd1725334060af49754c2df4d8731e606)
selects the oldest entries down to 16 GiB. It protects entries with modification
times in the last three hours. Go can update these timestamps up to an hour
after the previous update. Protected entries can keep the cache above target.
The size-only policy leaves Go's own age-based cleanup, the fuzz cache, and
the module cache unchanged.

A sweep defers during managed jobs, other sweeps, or visible Go builds.
Process detection is best effort. An unwrapped build can start during a sweep.
The policy rejects redirected caches, `GOCACHEPROG`, unsafe cache directories,
and missing or unrecognized Go cache markers. Investigate failures before
enabling eviction. Leave the private lock files in `~/Library/build-storage`
in place. The log retains up to 672 results with allocated bytes, proposed
or completed evictions, skips, and failures. It excludes build arguments and
command output. Eviction sizes measure cache entries. Actual APFS free space
can change by a different amount.

Review at least a week of observations. If the proposed evictions are suitable,
set `dc-tec.development.goCache.dryRun = false;` in the Darwin configuration,
review the build, and activate it. Restore `true` and reactivate to suspend
eviction. Set `dc-tec.development.goCache.enable = false;` to remove both
commands and the agent.

### Test the policy on macOS

From the repository root, build the pinned tool and run the disposable
fixtures with Go and Python 3.11 or later on PATH.

```console
trim=$(nix build --no-link --print-out-paths --impure --expr '
  (builtins.getFlake (toString ./.)).darwinConfigurations.darwin.pkgs.callPackage
    ./modules/darwin/build-storage/gocachetrim.nix { }
')
GOCACHETRIM="$trim/bin/gocachetrim" python3 -B modules/darwin/build-storage/test_policy.py -v
```

### Maintain other development storage

Homebrew removes cached downloads older than seven days during cleanup. Package
operations run its full cleanup at most once every seven days. This policy does
not run a scheduled background job.

After a successful test campaign, retain the required reports, source identity,
and qualification artifacts, then remove the campaign's runnable environment.
The repository's test harness owns that teardown. Identify containers and
volumes by their recorded IDs and verify ownership before removal. Preserve
failed or unfinished fixtures until the investigation is complete. A paused
task still owns its environment.

Reuse an existing checkout when concurrent edits do not require another
worktree. Before removing a completed worktree, preserve uncommitted source,
unpushed commits, and required ignored artifacts. Worktrees already share Git
objects, but each checkout can accumulate separate build output.

For temporary source snapshots on the same APFS volume, use macOS's native
copy-on-write copy to share disk blocks while keeping later writes independent:

```console
/bin/cp -cR -p source snapshot
```

Do not use hard links for mutable build or source files. Measure free space with
`df -h /System/Volumes/Data`; directory totals can count shared clone data more
than once. Review `docker system df` separately. Prune build cache only while
builds are idle, and inspect images and volumes before deleting them.

## Security and package overrides

See [eMudhra certificate distrust](emudhra-hardening.md) for CA policy, compiler
requirements, macOS bundle management, verification, and coverage limits.
See [Package overrides](package-overrides.md) for build compatibility exceptions
and the conditions for removing them.

## Build and activation

Update and validate the independent NixVim flake before pinning its revision in
this repository. Its Linux and Darwin checks are separate from the host checks.

Builds do not activate a generation. Review package changes and retain the
previous host generation before switching. Darwin activation also updates
Homebrew packages and runs Home Manager activation.

Use the qualified checkout or its built store path for activation. Verify the
flake path before using an `nh` alias; another checkout can contain an older
configuration. Host activation does not update a VM guest or container image.

Forge runs the `forge-dev` development VM. Before testing, switching, or
rebooting Forge, coordinate with active development or migration sessions.
Host activation can restart VM or network services. Confirm that guest fixtures
have reached a safe checkpoint before proceeding.

Chad uses a separate Nixpkgs input and kernel selection. Verify encrypted-storage
unlock, pool import, networking, and libvirt after a reboot. Keep ZFS pool
feature upgrades separate from a system update.

Follow the host-specific test, switch, and rollback procedures in the
[Forge](machine-forge.md) and [Chad](machine-chad.md) guides.
