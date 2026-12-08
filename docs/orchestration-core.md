# Direct-command orchestration core

The Python 3.13 core can save one versioned JSON profile and run it without a display. It is separate from the experimental Steam handoff adapter and bridge; the initial Steam profile editor does not yet control direct sessions, and there is no direct-core CLI. Milestone 0 established a conditional go for Steam integration, with important limitations; a direct subprocess starting does not prove Steam or iRacing integration.

Run the automated checks in the development container:

```sh
distrobox enter lapr-debian13 -- python3 -m pytest -q
```

The `tuxgrid.profile` module exposes `Profile`, `Command`, `Wrapper`, `Step`, `Readiness`, and `ProfileStore`. `ProfileStore()` uses `$XDG_CONFIG_HOME/tuxgrid/profile.json`, or `~/.config/tuxgrid/profile.json` when XDG_CONFIG_HOME is unset or relative; a path can be supplied explicitly. Version 1 stores a single profile. Writes use a private temporary file and atomic replacement; invalid files, unknown fields and unsupported versions are refused and left intact. Concurrent writers are not coordinated. Validation checks structure, not whether programs, directories, or devices exist.

Commands are an executable and argument array, with optional working directory and environment overrides. A null environment value removes a variable; an empty string sets it empty. There is no implicit shell expansion. Wrappers are ordered outermost first and receive the next command as arguments. An explicit shell executable and its arguments can be used when the author deliberately wants shell behavior.

`Session(profile).run()` is an async, one-shot operation returning `finished`, `failed`, or `cancelled`; `state`, `history`, `results`, and the bounded `diagnostics` deque expose progress. Before steps run in order, then the direct simulator is started, then after steps run in order. The simulator's direct child exit ends the session; a nonzero exit fails it. This does not follow detached descendants. Readiness supports process started, a path appearing, or a delay, each with a timeout. A required step failure aborts startup; an optional one is reported and startup continues. Process started is not application readiness. A configured `existing_path` is an explicit presence marker: if it exists, the step is skipped and nothing is owned or stopped. It is not process discovery, and a stale marker may incorrectly skip startup.

`session.cancel()` requests cancellation; the owner must keep the event loop alive and await `run()` until cleanup completes. On normal completion, failure, or cancellation, cleanup signals only exact direct children started by that session whose `stop_on_end` (or `simulator_stop_on_end`) is true. Termination is followed by bounded escalation to kill. The default is false, so those children may continue after cancellation or failure. No process groups or pre-existing processes are signalled; detached descendants are not managed. Closing a future UI must cancel and await its session before stopping the event loop. A crash or forced termination performs no cleanup or recovery, and surviving processes are not adopted by a later run. This core does not enforce a global single-session lock; its caller must do so.

Child output is discarded to avoid pipe deadlocks and inadvertent secret logging. Diagnostics report failures without dumping environment values, but executable paths in system errors may be visible. There is no persistent session log yet. Runtime startup failures are reported when attempted; there is no separate executable or device preflight yet. No real Steam, Proton, game, wheel, or companion-app test is implied by these automated tests.
