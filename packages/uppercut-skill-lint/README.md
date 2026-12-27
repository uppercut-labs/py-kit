# uppercut-skill-lint

Checks folders of agent skills: strict front matter, names and size limits, files that do not exist, settings that hide a skill from the model, and plugin manifests that do not match the skill folders. It changes nothing.

## Install

```sh
pip install uppercut-skill-lint
```

macOS, Linux and Windows, Python 3.10 or later. It installs PyYAML.

## Use

```console
$ skill-lint
skills/rename-files/SKILL.md: hidden-from-model: disable-model-invocation: true keeps the model from using this skill by itself
skills/rename-files/SKILL.md: dead-reference: it links to references/rules.md, which does not exist
skills/tidy/SKILL.md: front-matter: not valid YAML: mapping values are not allowed here in "<unicode string>", line 2, column 27: description: Tidy a folder: move, merge, delete. ^
2 skills: 3 found
```

Give it a repository, a skills folder or one skill. Without a path it reads the folder you are in. Every `SKILL.md` below it is a skill, also in folders such as `.claude/skills`.

| Option | Meaning |
| --- | --- |
| `--max-lines N` | `SKILL.md` must be shorter than this. Default 500 |
| `--openai` | Every skill needs an `agents/openai.yaml` with `display_name`, `short_description` and `default_prompt` |
| `--skip GLOB` | Paths to leave out, such as `"*/template/*"`. `*` matches `/` too |
| `--allow RULE:GLOB` | Findings that are fine, such as `"length:big-skill/SKILL.md"` |
| `--json` | Prints JSON |

`--skip` and `--allow` may be repeated. Their paths start at the folder being checked.

| Exit status | Meaning |
| --- | --- |
| 0 | Nothing wrong |
| 1 | Something was found |
| 2 | Wrong use, a folder that cannot be read, or a path with no skill to check |

## What it finds

| Rule | Meaning |
| --- | --- |
| `front-matter` | Missing, never closed, not valid YAML, a key twice, or not UTF-8. A description with a colon and a space has to be in quotes |
| `name` | Missing, not the folder's name, over 64 characters, or more than small letters, digits and single hyphens |
| `description` | Missing, over 1,024 characters, with an XML tag, or over 1,536 together with `when_to_use`, where Claude Code cuts the listing |
| `compatibility` | Over 500 characters |
| `length`, `body` | A `SKILL.md` that is too long, or has no instructions |
| `hidden-from-model` | A setting that leaves the skill to a person typing its name, in `SKILL.md` or `agents/openai.yaml` |
| `dead-reference` | A link in any of the skill's Markdown files, a file of its own that `SKILL.md` names in code marks, or an icon, that does not exist |
| `leaves-skill` | A link to a file outside the skill. It is dead where the skill is installed alone. A link to the `SKILL.md` of the skill next door is fine |
| `nested-skill` | A `SKILL.md` inside another skill. Supporting material belongs in `references/` |
| `openai` | `agents/openai.yaml` is not valid YAML, or its `default_prompt` does not mention `$skill-name` |
| `plugin` | A plugin manifest that lists a skill that is not there, leaves one out, or has another name or version than the manifest for the next host |

The name, description and compatibility limits are those of the [Agent Skills specification](https://agentskills.io/specification).

## Hidden from the model

A skill helps when the model can pick it up by itself. These settings stop that, and each host spells it another way: `disable-model-invocation: true`, `user-invocable-only: true`, `policy.allow_implicit_invocation: false`, `invocation: user` and the like, at the top or inside a block for one host. Only a real `true` or `false` counts: to a host, `disable-model-invocation: no` is the text "no". `user-invocable: false` is fine, because it only takes the skill out of the person's menu.

[tests/cases/invocability.json](https://github.com/uppercut-labs/py-kit/blob/main/packages/uppercut-skill-lint/tests/cases/invocability.json) holds the examples, for checkers in other languages. Every text under `hidden` must be found, none under `visible` may be, and one under `invalid` must be refused.

## In Python

```python
from pathlib import Path
from uppercut_skill_lint import Settings, hidden_settings, lint, read_document

report = lint([Path("skills")], Settings(allow=("length:big-skill/*",)))
report.is_clean  # False when there was no skill, too
report.findings  # rule, file and message of each

document = read_document(Path("skills/tidy/SKILL.md").read_text(encoding="utf-8"))
document.fields["description"], hidden_settings(document.fields)
```

## Beside the hosts' own checkers

- `claude plugin validate --strict` checks the manifests. In version 2.1.358 it passes a skill with broken YAML, a wrong name, a dead link or a description of 3,000 characters. Run both.
- `skills-ref validate` checks one skill's front matter against the specification, and refuses the extra fields that Claude Code reads.

## Limits

- It does not judge whether a description is any good, or whether the instructions work.
- Links to folders are not followed, so a skill that is linked into the folder is checked where it really is, or not at all.
- On a disk that takes `Rules.md` and `rules.md` for the same file, as most Macs do, a link in the wrong case passes.
- Web links are not opened, and `<img src="...">` is not read.
- A file named in code marks counts only when the skill has the folder: without a `scripts/` folder, `scripts/build.py` is taken for a file of some other project.
- Home folders, private names and tokens are not looked for. A scanner for those does that better.

## License

MIT
