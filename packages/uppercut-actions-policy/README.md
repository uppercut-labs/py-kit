# uppercut-actions-policy

Checks GitHub Actions workflow files against a written policy, by line. The runner rules depend on whether the repository is public or private, which no other linter asks: a private repository pays for every minute on GitHub's machines, and a public one must not run strangers' pull requests on yours.

It reads files and calls no network. Run it before a push, in a hook or over many checkouts. [actionlint](https://github.com/rhysd/actionlint) checks syntax and [zizmor](https://docs.zizmor.sh) looks for security holes; use them for that.

```sh
pip install uppercut-actions-policy
```

macOS, Linux and Windows, Python 3.10 or later. It reads workflows with PyYAML, because a pattern misses runners in lists and matrixes.

## Use

```console
$ actions-policy --visibility private
.github/workflows/check.yml:13: hosted-in-private: ubuntu-latest is GitHub's, and this repository is private
checked 1 workflow file(s): 1 finding(s)
$ actions-policy --visibility public
checked 1 workflow file(s): no finding(s)
```

| Option | What it does |
| --- | --- |
| `PATH ...` | Repositories or single workflow files. The current folder when left out |
| `--visibility public\|private\|ask` | Needed. `ask` runs `gh repo view` in the repository, the only thing here that uses a network. An internal repository counts as private |
| `--json` | Prints `{"checked": N, "findings": [{"file", "line", "rule", "message"}]}` |
| `--no-workflows-ok` | Lets a repository without workflow files pass |
| `--rules` | Lists the rules |

| Exit code | Meaning |
| --- | --- |
| 0 | Every file keeps every rule |
| 1 | A file breaks a rule |
| 2 | Wrong usage, a file that could not be read, or nothing to check |

From Python: `check_workflow(text, "private")` returns a tuple of `Finding(rule, line, message)`.

## Rules

| Rule | What it wants |
| --- | --- |
| `hosted-in-private` | No GitHub-hosted runner in a private repository. A job that runs `npm publish` with `id-token: write` is let through, because npm takes a trusted upload only from GitHub's machines |
| `larger-runner` | No larger runner anywhere: labels ending in `-large` or `-xlarge`, or naming a number of cores |
| `self-hosted-in-public` | No self-hosted runner in a public repository |
| `unknown-runner` | The file itself says which runner a job gets. A made-up label, a runner group, an input or a computed matrix does not |
| `pinned-action` | Every action is pinned to a full commit, with its version in a comment |
| `checkout-token` | `actions/checkout` has `persist-credentials: false` |
| `permissions` | `contents: read` and nothing more at the top. A job that needs more asks for it itself, by name and not with `write-all` or `read-all` |
| `time-limit` | Every job has `timeout-minutes` |
| `cancel-old-runs` | A workflow that pull requests start has a concurrency group with `cancel-in-progress` |
| `pull-request-target` | Not used |
| `secret-in-check` | A workflow that pull requests start uses no secret but `GITHUB_TOKEN`, and hands none on with `secrets: inherit` |
| `schedule` | Nothing runs on a schedule |

A job whose `if` is plainly `false` gets no runner finding. Standard labels are the ones in GitHub's [runner reference](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) on December 26, 2026, Mac runners included.

To allow one thing, say so and say why, on that line or the line above:

```yaml
on:
  # actions-policy: allow schedule, the feed changes only at night
  schedule:
    - cron: "0 6 * * *"
```

Without a reason, or with a rule that does not exist, the comment is a finding of its own.

## Limits

- It reads files. It does not know whether a workflow is switched off on GitHub, or what the account's settings allow.
- A workflow called from another repository is an `unknown-runner`, because its runner is chosen there.
- It does not read shell scripts for secrets or for what they start.

## License

MIT
