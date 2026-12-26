# uppercut-win-ssh

Runs PowerShell or cmd on a Windows machine over ssh, from a Mac, Linux or Windows. You write the script as you would at a prompt there; nothing has to be quoted for the trip, and the script's real exit code comes back.

A command line typed here passes through your shell, through ssh, which joins the words, through the Windows account's default shell and through the PowerShell that is started. Each reads quotes its own way, errors arrive as `#< CLIXML`, and any failure becomes exit code 1. win-ssh always sends the same short encoded starter, and the script, its arguments and its data follow over standard input.

```sh
pip install uppercut-win-ssh
```

macOS, Linux and Windows, Python 3.10 or later, with `ssh`. No other dependencies. On the machine it runs scripts on: OpenSSH Server and PowerShell 7, or the Windows PowerShell 5.1 that is always there with `--shell powershell`. ssh has to work without a prompt.

## Use

```sh
$ win-ssh workstation -c 'param($Name) "got $Name"; exit 7' --arg 'Name="quoted" & $odd'
got "quoted" & $odd
$ echo $?
7
$ win-ssh workstation -c "Get-Item './no such file'"
ERROR: Get-Item: /tmp/win-ssh-981c0cc8-20e1-41cd-adac-9dc49e338ffa.ps1:1
Line |
   1 |  Get-Item './no such file'
     |  ~~~~~~~~~~~~~~~~~~~~~~~~~
     | Cannot find path '/root/no such file' because it does not exist.
$ echo $?
1
```

A longer script, from a quoted heredoc or a file:

```sh
win-ssh workstation <<'PS'
Get-ChildItem C:\dev -Directory | Select-Object Name, LastWriteTime
"free GB: {0:n1}" -f ((Get-PSDrive C).Free / 1GB)
PS

printf %s "$TOKEN" | win-ssh workstation -f deploy.ps1 --arg Version=1.2.0 --switch Force --stdin -
```

| Option | What it does |
| --- | --- |
| `-c <script>`, `-f <file>` | The script. Without either it is read from standard input |
| `--arg <name>=<value>` | A named parameter, as text. PowerShell turns it into the parameter's own type |
| `--switch <name>` | A switch parameter, turned on |
| `--stdin <file>` | Data for the script, in `$WinSshStdin`; `-` is standard input. This is the way for a secret: it is in no command line, log or file |
| `--shell pwsh\|powershell\|cmd` | PowerShell 7 (default), Windows PowerShell 5.1, or a `.cmd` file run by `cmd.exe` |
| `--timeout <seconds>` | Give up after this long. Default 600 |
| `--ssh <command>` | ssh and its options, as in `--ssh "ssh -F my_config"`. Default: `WIN_SSH`, or `ssh`. On Windows a backslash in it is a part of a path |

### Exit codes

| Code | Meaning |
| --- | --- |
| the script's | What it passed to `exit`, or how its last command ended, as in a shell script. An error nobody caught is 1 |
| 2 | Wrong usage |
| 124 | No answer in time |
| 255 | The script did not start, or its end is not known |

A script can use the same numbers; the last line on standard error starts with `win-ssh:` when it was win-ssh. A Windows code that does not fit here is cut to its low byte, but a failure never becomes 0, and the full number is printed.

### From Python

```python
from uppercut_win_ssh import run_script

result = run_script("workstation", "param($Name) (Get-Item $Name).Length", {"Name": r"C:\a b.txt"})
result.code, result.stdout, result.stderr
```

`run_script(host, script, arguments, *, data, shell, timeout_seconds, ssh)` returns a `Result` for any script that ended, whatever its code. It raises `HostUnreachable` when the script did not start, `CommandLost` when it started and its end is not known, and `TimedOut`; all three are `WinSshError`.

## Rules it keeps

- Nothing you pass is ever part of a command line, on either side.
- A command that failed in the middle does not fail a script that went on to succeed, and one that failed at the end does.
- `$ErrorActionPreference` is `Stop`: an error ends the script. Add `-ErrorAction SilentlyContinue` to a command that may fail.
- The end of a script is reported with a mark that is new for each run, so nothing a script prints can pass for it, and a run without that mark is never called a success.
- The script is in a temporary file while it runs and is removed after. One left behind by a lost connection is removed by the next run a day later.

## Limits

- Output comes when the script has ended, not while it runs, and is text in UTF-8, not bytes.
- Tables and lists are laid out 300 characters wide. Plain strings are never cut.
- A script that calls `[Environment]::Exit` itself hides its end; use `exit`.
- With `cmd`, write the text as in a `.cmd` file: `%%i` in a `for`, not `%i`. It is started from PowerShell 7, and there are no named arguments.
- Windows ends a script with its connection. A job that must go on needs a scheduled task or `Win32_Process` there.

## License

MIT
