# uppercut-tailscale-serve-mac

Put a local web server at a path of this machine's tailnet address, and take it away again, without disturbing what else is there. It is the macOS and Linux twin of the [TailscaleServe PowerShell module](https://github.com/uppercut-labs/ps-kit/tree/main/packages/tailscale-serve): the same words, rules and refusals, in Python.

It only ever runs `tailscale serve`, never `tailscale funnel`, so nothing becomes public.

macOS and Linux, Python 3.9 or later, standard library only. It runs with the `python3` that comes with macOS. On Windows it refuses every change: use the PowerShell module there.

```sh
pip install uppercut-tailscale-serve-mac
```

## Use

```console
$ tailscale-serve-mac add /docs http://127.0.0.1:8766/docs
Added https://machine.tailnet.example/docs -> http://127.0.0.1:8766/docs

$ tailscale-serve-mac add /docs http://127.0.0.1:8766/docs
Unchanged https://machine.tailnet.example/docs -> http://127.0.0.1:8766/docs

$ tailscale-serve-mac add /docs http://127.0.0.1:9000
tailscale-serve-mac: The Serve path '/docs' on port 443 already maps to Proxy http://127.0.0.1:8766/docs. Use --force to replace it. It was left unchanged.

$ tailscale-serve-mac list
https://machine.tailnet.example/ Proxy http://127.0.0.1:8787
https://machine.tailnet.example/docs Proxy http://127.0.0.1:8766/docs

$ tailscale-serve-mac remove /docs --target http://127.0.0.1:8766/docs
Removed /docs on port 443
```

A page with an HTTPS port of its own:

```sh
port=$(tailscale-serve-mac free-port 8470 8499)
tailscale-serve-mac add / http://127.0.0.1:4470 --https-port "$port"
tailscale-serve-mac remove / --allow-root --https-port "$port" --target http://127.0.0.1:4470
```

From Python:

```python
from uppercut_tailscale_serve_mac import add_serve_path, remove_serve_path

print(add_serve_path("/docs", "http://127.0.0.1:8766/docs").url)
remove_serve_path("/docs", target="http://127.0.0.1:8766/docs")
```

## Commands

| Command | PowerShell | What it does |
| --- | --- | --- |
| `add PATH TARGET` | `Add-TsServePath` | Map a path to an `http://` or `https://` target. `Added`, `Updated` or `Unchanged` |
| `remove PATH` | `Remove-TsServePath` | Remove one path. `Removed` or `Absent` |
| `list [PATH]` | `Get-TsServePath` | List the paths, with their kind (`Proxy`, `Path`, `Text`, `Redirect`, `Other`) and target |
| `free-port FIRST LAST` | | The first port that Serve does not use for HTTPS, TCP or Funnel |

| Option | With | What it does |
| --- | --- | --- |
| `--https-port` | `add`, `remove`, `list` | Another HTTPS port than 443. `list` shows every port without it |
| `--force` | `add` | Replace a path that points somewhere else |
| `--require-root TARGET` | `add` | Refuse unless `/` proxies to this target |
| `--target TARGET` | `remove` | Refuse unless the path proxies to this target, so a clean-up takes away only its own |
| `--allow-root` | `remove` | Allow removing `/` |
| `--what-if` | `add`, `remove` | Say what would be done and run nothing |
| `--json` | all | Print JSON with the property names of the PowerShell objects, and `Url` |
| `--executable`, `--socket` | all | The program's path, and the socket of a second `tailscaled` |

Exit codes: 0 done or nothing to do, 1 refused or failed, 2 wrong arguments. Errors are one line on standard error.

The Python functions are `add_serve_path`, `remove_serve_path`, `get_serve_paths`, `free_https_port` and `assert_no_funnel`. They take `tailscale=Tailscale(executable=..., socket=...)` and raise `TailscaleServeError`, or its subclass `WrongArgumentError` for a path, target or port that can never work.

## Rules it keeps

- It reads `tailscale serve status --json` first and refuses to go on when that fails or is not JSON.
- A path that proxies to the target already is left alone and nothing is run. Targets are compared without a slash at the end and without regard to case in the host, paths without a slash at the end and with case.
- A path that points somewhere else stays, unless `--force` is given. The replacement keeps the path's spelling, so `/docs/` does not become `/docs`.
- A path counts only under the name that the machine has now. Tailscale keeps what was set under an earlier name and no longer serves it: `list` still shows it, `add` and `remove` leave it alone.
- A port set up with `tailscale serve --http` is refused, and `list` shows its paths as `http://`.
- A port with Funnel on is refused, also when Funnel runs in a terminal at that moment.
- After a change it reads the configuration again and confirms the path, that Funnel is still off, and that every other path on the port is the same.
- It removes with `--set-path` every time. `tailscale serve --https=443 off`, which Tailscale itself suggests, removes every path on the port.
- One change at a time for each user, with a lock in `~/.local/state`, so two scripts do not take each other's change for a disturbance.
- `tailscale serve` can wait for somebody to turn HTTPS on for the tailnet, or end with exit code 0 and have done nothing. Both are errors here, with what it said.
- The program is looked for on `PATH`, then where Homebrew and the Tailscale app put it, because a job started by launchd has neither on its `PATH`.

## Differences from the PowerShell module

- `--target` on `remove`, `free-port`, `--socket`, `Url`, the lock and the time limit are only here.
- A target that differs only in capitals in its path is another target here. The module takes it for the same one.
- The module does not ask what the machine is called, so a path under an earlier name counts there.
- Funnel in a terminal is only noticed here. Tailscale itself refuses the change then.
- Tailscale Services (`svc:` names) and reading the text form of the status are only there.

## License

MIT
