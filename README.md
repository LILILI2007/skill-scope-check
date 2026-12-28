# Skill Scope Check

See which Codex skill names still have an enabled copy after disabling
one path. Compare the actual entries returned by the
[Codex app server](https://developers.openai.com/codex/app-server/).
Related reports include [path-specific disables](https://github.com/openai/codex/issues/23987)
and [duplicate installations](https://github.com/openai/codex/issues/44172).

## Run locally

Download the release source ZIP, extract it and copy
`skill_scope_check.py` anywhere. Use Python 3.9+ with the standard library.
Run from the workspace you want to inspect. Supply the absolute path to a
trusted native Codex CLI executable. On Windows use the actual codex.exe
for the installation you want to inspect. Check its version, particularly
if you have both desktop and npm installations. Shell wrappers such as
codex.cmd are unsupported.

```sh
python /tools/skill_scope_check.py --codex /opt/bin/codex
python /tools/skill_scope_check.py --codex /opt/bin/codex --paths --compare --json
```

Live mode starts a new local `codex app-server`, initializes it and requests
`skills/list` with forceReload for the current directory. No model turn,
skill execution request or config write is sent. Codex itself can load
configuration, access the network and update its own state during startup.
Use a trusted workspace and installation. This is the CLI's view and can
differ from a running desktop session. The protocol is experimental.

## Offline example

Save this synthetic skills/list result as skills.json.

```json
{"data":[{"cwd":"/demo","errors":[],"skills":[
  {"name":"format","scope":"user","path":"/a/SKILL.md","enabled":false},
  {"name":"format","scope":"repo","path":"/b/SKILL.md","enabled":true}
]}]}
```

```sh
python skill_scope_check.py --input skills.json
```

Expect `partial-disable 'format' enabled 1 disabled 1` and exit 1.
Change the second entry to false and expect zero findings and exit 0.
Pass a single JSON result or its response envelope. Use `--input -`
for standard input. Offline mode never opens paths in the response.

## Read the report

* Each workspace is evaluated independently and numbered from zero.
  Names and source path strings match exactly. Repeated records with
  matching name, path, scope and state count once. Aliases can still refer
  to one physical file. The entry count includes repetitions.
* `multiple-enabled` indicates at least two enabled paths.
  `partial-disable` indicates one enabled path plus disabled copies.
  Review which sources you want enabled. Use `--paths` locally to locate
  them and repeat the check after changes. There is no automatic cleanup,
  precedence prediction or guarantee that a name can be invoked.
* `--compare` in live mode reads the SKILL.md files for flagged groups,
  including disabled sources. It follows filesystem links. Use only with
  trusted local paths. Identical bytes say nothing about companion files.
  Line endings alone can yield `different`.
* `--json` emits an array with index, entries and findings per workspace.
  Paths are opt-in. Names and scopes may still be private. Keep saved
  responses and reports local.
* Exit 0 means no flagged groups, 1 means review, 2 means incomplete
  scan or usage error. Check discovery errors, required fields, executable
  and file access. Limits include 16 MiB input or protocol output, 2 MiB
  per compared file and a 30 second live process timeout.

Run `python -m unittest -v` in the extracted folder. Tested on Windows
with Python 3.9, 3.11, 3.12 and 3.14 and live with Codex CLI 0.147.0.
MIT license.
