from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from uppercut_skill_lint import lint

from .conftest import Outcome, Project, entry


def test_good_skills_pass(project: Project) -> None:
    project.write(
        {
            "skills/rename/SKILL.md": entry(
                "rename",
                body='\nRun `scripts/rename.py`, then read [the rules](references/rules.md#names "Rules") and\n[tidy](../tidy/SKILL.md).\n',
            ),
            "skills/rename/scripts/rename.py": "",
            "skills/rename/references/rules.md": "Back to [the start](../SKILL.md). See [the web](https://example.com/x.md).\n",
            "skills/tidy/SKILL.md": entry("tidy", description=">-\n  Tidy: folders and files.\n  Use when a folder is a mess."),
        }
    )
    outcome: Outcome = project.lint()
    assert (outcome.code, outcome.out, outcome.err) == (0, "2 skills: nothing wrong\n", "")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("# Alpha\n", "there is no front matter"),
        ("---\nname: alpha\ndescription: x\n", "the front matter is never closed"),
        ("---\nname: alpha\ndescription: Use it: often\n---\nx\n", "not valid YAML: mapping values are not allowed here"),
        ("---\nname: alpha\nname: beta\ndescription: x\n---\nx\n", "not valid YAML: the key 'name' is there twice"),
        ("---\n- alpha\n---\nx\n", "not a mapping of names to values"),
        ("---\n---\nx\n", "there is no name"),
    ],
)
def test_front_matter_that_a_strict_host_refuses(project: Project, text: str, message: str) -> None:
    outcome: Outcome = project.write({"alpha/SKILL.md": text}).lint()
    assert outcome.code == 1
    assert message in outcome.out


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ("? [a, b]\n: 1\n", "a key is not a text"),
        ("size: !!int big\n", "not usable YAML"),
        (f"deep: {'[' * 3000}{']' * 3000}\n", "not usable YAML"),
    ],
)
def test_odd_yaml_is_a_finding_and_not_a_crash(project: Project, extra: str, message: str) -> None:
    outcome: Outcome = project.write({"alpha/SKILL.md": entry("alpha", extra), "beta/SKILL.md": entry("gamma")}).lint()
    assert outcome.code == 1 and message in outcome.findings[0] and "beta/SKILL.md: name" in outcome.findings[1]


def test_a_date_is_text(project: Project) -> None:
    assert project.write({"alpha/SKILL.md": entry("alpha", "updated: 2026-02-30\n")}).lint().code == 0


def test_a_file_that_is_not_text(project: Project) -> None:
    project.write({"alpha/SKILL.md": ""})
    (project.folder / "alpha/SKILL.md").write_bytes(b"---\nname: \xff\xfe\n---\n")
    assert project.lint().findings == ["alpha/SKILL.md: front-matter: the file is not UTF-8 text"]


def test_windows_line_ends_and_a_byte_order_mark(project: Project) -> None:
    project.write({"alpha/SKILL.md": "\ufeff" + entry("alpha").replace("\n", "\r\n")})
    assert project.lint().code == 0


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("Beta", 'the name is "Beta" and the folder is "alpha"'),
        ("al--pha", "may only have small letters, digits and single hyphens"),
        ("a" * 65, "the name has 65 characters; 64 is the most"),
        ("12", "there is no name (a text)"),
        ('""', "there is no name (a text)"),
    ],
)
def test_names(project: Project, name: str, message: str) -> None:
    outcome: Outcome = project.write({"alpha/SKILL.md": entry(name)}).lint()
    assert outcome.code == 1
    assert message in outcome.out


@pytest.mark.parametrize(
    ("description", "extra", "message"),
    [
        ("", "", "there is no description"),
        ("7", "", "there is no description"),
        ("x" * 1025, "", "the description has 1025 characters; 1024 is the most"),
        ("x" * 1000, f"when_to_use: {'y' * 600}\n", "description and when_to_use have 1600 characters"),
        ("Use <example>this</example>", "", "holds the tag <example>"),
        ("x", f"compatibility: {'z' * 501}\n", "compatibility must be a text of at most 500 characters"),
    ],
)
def test_limits(project: Project, description: str, extra: str, message: str) -> None:
    outcome: Outcome = project.write({"alpha/SKILL.md": entry("alpha", extra, description=description)}).lint()
    assert outcome.code == 1
    assert message in outcome.out


def test_the_exact_limits_pass(project: Project) -> None:
    name: str = "a" * 64
    project.write({f"{name}/SKILL.md": entry(name, description="x" * 1024, body="\n" + "x\n" * 494)})
    assert project.lint().code == 0


def test_length_and_body(project: Project) -> None:
    project.write({"alpha/SKILL.md": entry("alpha", body="x\n" * 496), "beta/SKILL.md": entry("beta", body="\n")})
    assert project.lint().findings == [
        "alpha/SKILL.md: length: 500 lines; from 500 on, move detail to files in references/",
        "beta/SKILL.md: body: there are no instructions below the front matter",
    ]
    assert len(project.lint("--max-lines", "501").findings) == 1


def test_references(project: Project) -> None:
    project.write(
        {
            "docs/guide.md": "x",
            "skills/alpha/SKILL.md": entry(
                "alpha",
                body=(
                    "\n[gone](references/gone.md) [guide](../../docs/guide.md) [part](#steps) [own]($HOME/x.md)\n"
                    "Run `python scripts/missing.py --fast`, write `assets/logo.png`, `scripts/<name>.py` or `scripts/*.sh`.\n"
                    "```md\n[not a link](nowhere.md)\n```\n`[nor this](nowhere.md)`\n"
                ),
            ),
            "skills/alpha/scripts/real.py": "",
            "skills/alpha/references/deep.md": "[space](my%20notes.md) and [none](other.md) and `scripts/elsewhere.py`\n",
            "skills/alpha/references/my notes.md": "x",
        }
    )
    assert project.lint().findings == [
        "skills/alpha/SKILL.md: dead-reference: it links to references/gone.md, which does not exist",
        (
            "skills/alpha/SKILL.md: leaves-skill: it links to ../../docs/guide.md, outside the skill, "
            "so the link is dead where the skill is installed alone"
        ),
        "skills/alpha/SKILL.md: dead-reference: it names scripts/missing.py, which does not exist",
        "skills/alpha/references/deep.md: dead-reference: it links to other.md, which does not exist",
    ]


@pytest.mark.parametrize(
    "link",
    [
        "[x](<references/my rules.md>)",
        "[x][rules]\n\n[rules]: references/gone.md 'Rules'",
        "[x](gone.md (Rules))",
        "```x``` is code\n[x](gone.md)",
        "[x](a%00b.md)",
        f"[x]({'a' * 300}.md)",
    ],
)
def test_every_way_to_write_a_link_is_read(project: Project, link: str) -> None:
    outcome: Outcome = project.write({"alpha/SKILL.md": entry("alpha", body=f"\n{link}\n")}).lint()
    assert outcome.code == 1 and len(outcome.findings) == 1
    assert ": dead-reference: it links to " in outcome.out.replace("\0", "")


def test_links_that_are_fine_in_every_way_to_write_them(project: Project) -> None:
    body: str = "\n[x](<my rules.md> (Rules)) [y][r] [z](<https://example.com/a b>) and a note[^1].\n\n[r]: my%20rules.md\n[^1]: gone.md\n"
    project.write({"alpha/SKILL.md": entry("alpha", body=body), "alpha/my rules.md": "x"})
    assert project.lint().out == "1 skill: nothing wrong\n"


def test_a_skipped_path_is_left_out_of_a_skill_too(project: Project) -> None:
    project.write({"alpha/SKILL.md": entry("alpha"), "alpha/template/page.md": "[x](gone.md)\n"})
    assert project.lint().code == 1
    assert project.lint("--skip", "alpha/template/*").code == 0


def test_a_skill_inside_a_skill(project: Project) -> None:
    project.write({"alpha/SKILL.md": entry("alpha"), "alpha/more/beta/SKILL.md": entry("beta")})
    assert project.lint().findings == [
        "alpha/more/beta/SKILL.md: nested-skill: it is inside the skill alpha; make it a file in its references/"
    ]
    assert project.lint("--skip", "alpha/more/*").code == 0


def test_a_repository_that_is_one_skill_may_sit_in_any_folder(project: Project) -> None:
    project.write({"SKILL.md": entry("alpha")})
    assert "the folder is" in project.lint().out
    project.write({".git/HEAD": "ref: refs/heads/main\n"})
    assert project.lint().code == 0


def test_openai_settings(project: Project) -> None:
    good: str = 'interface:\n  display_name: "A"\n  short_description: "B"\n  default_prompt: "Use $%s to rename."\n'
    project.write(
        {
            "alpha/SKILL.md": entry("alpha"),
            "alpha/agents/openai.yaml": good % "pack:alpha",
            "beta/SKILL.md": entry("beta"),
            "beta/agents/openai.yaml": good % "beta-two" + '  icon_small: "./assets/small.png"\n',
            "gamma/SKILL.md": entry("gamma"),
            "omega/SKILL.md": entry("omega"),
            "omega/agents/openai.yaml": "interface: {display_name: A: B}\n",
        }
    )
    always: list[str] = [
        "beta/agents/openai.yaml: openai: interface.default_prompt does not mention $beta",
        "beta/agents/openai.yaml: dead-reference: interface.icon_small names ./assets/small.png, which does not exist",
    ]
    found: list[str] = project.lint().findings
    assert found[:2] == always
    assert found[2].startswith("omega/agents/openai.yaml: openai: not valid YAML")
    assert "gamma/agents/openai.yaml: openai: the file does not exist" in project.lint("--openai").findings


def test_findings_that_are_fine(project: Project) -> None:
    project.write({"alpha/SKILL.md": entry("beta"), "gamma/SKILL.md": entry("delta")})
    assert [line.split(":")[0] for line in project.lint("--allow", "name:alpha/*").findings] == ["gamma/SKILL.md"]
    assert len(project.lint("--allow", "length:alpha/*").findings) == 2


def test_no_skill_is_never_a_pass(project: Project) -> None:
    project.write({"README.md": "x", "node_modules/x/SKILL.md": entry("x")})
    for arguments in ((), ("missing",), ("README.md",), ("--skip", "*")):
        outcome: Outcome = project.lint(*arguments)
        assert outcome.code == 2, arguments
        assert outcome.out == ""
        assert outcome.err.startswith("skill-lint: ")
    assert not lint([project.folder]).is_clean


def test_one_path_without_a_skill_is_no_pass_either(project: Project) -> None:
    project.write({"skills/alpha/SKILL.md": entry("alpha"), "plugin/skill/readme.md": "x"})
    outcome: Outcome = project.lint("skills", "plugin")
    assert (outcome.code, outcome.err) == (2, "skill-lint: no SKILL.md under plugin\n")
    assert not lint([project.folder / "skills", project.folder / "plugin"]).is_clean


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root can read every folder")
def test_a_folder_that_cannot_be_read_is_no_pass(project: Project) -> None:
    project.write({"skills/alpha/SKILL.md": entry("alpha"), "skills/beta/SKILL.md": entry("wrong")})
    (project.folder / "skills/beta").chmod(0)
    try:
        assert project.lint().code == 2
    finally:
        (project.folder / "skills/beta").chmod(0o755)


def test_hidden_folders_and_several_paths(project: Project) -> None:
    project.write({".claude/skills/alpha/SKILL.md": entry("alpha"), ".agents/skills/alpha/SKILL.md": entry("alpha")})
    assert project.lint().out == "2 skills: nothing wrong\n"
    assert project.lint(".claude/skills", ".claude/skills/alpha").out == "1 skill: nothing wrong\n"


def test_a_name_that_the_terminal_cannot_show(project: Project) -> None:
    project.write({"alpha/SKILL.md": entry("alpha", body="\n[x](✓.md)\n")})
    outcome: Outcome = project.lint(encoding="ascii")
    assert (outcome.code, outcome.findings) == (
        1,
        ["alpha/SKILL.md: dead-reference: it links to \\u2713.md, which does not exist"],
    )


def test_json(project: Project) -> None:
    outcome: Outcome = project.write({"alpha/SKILL.md": entry("beta")}).lint("--json")
    assert json.loads(outcome.out) == {
        "ok": False,
        "skills": ["alpha"],
        "findings": [{"rule": "name", "file": "alpha/SKILL.md", "message": 'the name is "beta" and the folder is "alpha"'}],
    }
    assert outcome.code == 1


def manifest(**fields: object) -> str:
    return json.dumps({"name": "pack", "version": "1.2.0", **fields})


def test_plugin_lists_match_the_folders(project: Project) -> None:
    project.write(
        {
            "skills/alpha/SKILL.md": entry("alpha"),
            "skills/beta/SKILL.md": entry("beta"),
            ".claude-plugin/plugin.json": manifest(skills=["./skills/alpha", "./skills/gone"]),
        }
    )
    assert project.lint().findings == [
        ".claude-plugin/plugin.json: plugin: skills lists ./skills/gone, where there is no skill",
        ".claude-plugin/plugin.json: plugin: skills leaves out skills/beta",
    ]
    for listed in (["./skills/alpha", "./skills/beta"], "./skills/", None):
        project.write({".claude-plugin/plugin.json": manifest(skills=listed)})
        assert project.lint().code == 0, listed


def test_a_plugin_may_list_skills_beside_it(project: Project) -> None:
    project.write(
        {
            "skills/alpha/SKILL.md": entry("alpha"),
            "skills/beta/SKILL.md": entry("beta"),
            "pack/.claude-plugin/plugin.json": manifest(skills=["../skills/alpha"]),
        }
    )
    assert project.lint().findings == ["pack/.claude-plugin/plugin.json: plugin: skills leaves out ../skills/beta"]


def test_manifests_for_two_hosts_agree(project: Project) -> None:
    schema: str = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
    project.write(
        {
            "plugin/skills/alpha/SKILL.md": entry("alpha"),
            "plugin/.claude-plugin/plugin.json": manifest(),
            "plugin/.codex-plugin/plugin.json": manifest(name="dev-123", version="1.1.0"),
            "plugin/plugin.json": "\ufeff" + json.dumps({"$schema": schema, "name": "pack", "version": "1.2.0"}),
            "other/plugin.json": '{"id": "not an agent plugin"}',
        }
    )
    assert project.lint().findings == [
        'plugin/.codex-plugin/plugin.json: plugin: name is "dev-123", and "pack" in .claude-plugin/plugin.json',
        'plugin/.codex-plugin/plugin.json: plugin: version is "1.1.0", and "1.2.0" in .claude-plugin/plugin.json',
    ]


def test_a_broken_manifest(project: Project) -> None:
    project.write({"skills/alpha/SKILL.md": entry("alpha"), ".claude-plugin/plugin.json": '{"name": "pack",'})
    assert project.lint().findings[0].startswith(".claude-plugin/plugin.json: plugin: not valid JSON")


def test_the_checked_folder_is_left_alone(project: Project, tmp_path: Path) -> None:
    project.write({"alpha/SKILL.md": entry("beta")})
    before: list[Path] = sorted(tmp_path.rglob("*"))
    project.lint()
    assert sorted(tmp_path.rglob("*")) == before
