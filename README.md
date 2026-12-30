# Skill Scope Check

See which Codex skill names still have an enabled copy after disabling
one path. Compare the actual entries returned by the
[Codex app server](https://developers.openai.com/codex/app-server/).
Related reports include [path-specific disables](https://github.com/openai/codex/issues/23987)
and [duplicate installations](https://github.com/openai/codex/issues/44172).

## Check local headers before discovery

A skill can fail validation before it appears in the registry.
See [unquoted names](https://github.com/openai/codex/issues/64757)
and [template descriptions](https://github.com/openai/codex/issues/37052).
Install PyYAML in your virtual environment for this optional mode only.

```sh
python -m pip install PyYAML==6.0.3
python skill_scope_check.py --frontmatter ./on/SKILL.md --frontmatter ./demo/SKILL.md --json
```

For example, `name: on` produces `expected-string` with type `bool`.
Quote the name as `name: "on"`. Replace a sequence like
`description: [TODO: explain usage]` with a real string such as
`description: "Explain build failures when a local test run fails."`

Reports use one-based file numbers in argument order and key lines
where available. Add `--paths` to include filenames. Exit 0 means no
findings, 1 means review the findings, 2 means an incomplete check
(such as missing dependency or unreadable file).

Use trusted local regular files with stable ancestors. The UTF-8 YAML
header must begin at byte zero and end within 64 KiB with a standalone
`---` line (LF or CRLF). The check composes PyYAML SafeLoader nodes
without constructing objects. It requires string keys at the top level,
flags duplicate top-level keys and requires nonblank string values for
`name` and `description`. Merge keys are unsupported. Other fields,
name syntax, length, body and actual Codex discovery are outside this
check. Other YAML loaders can interpret the same scalar differently.

### Check names before installing a batch of skills

~~~sh
python skill_scope_check.py --codex-names --frontmatter one/SKILL.md --frontmatter two/SKILL.md --json
~~~

The optional check trims whitespace, collapses whitespace runs to one
space and compares names case-sensitively. It does not print names.
Combine with `--codex-fields` to review field placement too.

* `name-too-long` gives the normalized Unicode code point count in
  `actual` and a limit of 64. Shorten the name and update references.
* `same-name` gives the first file number in `first_index`. Even a
  nonbreaking space can collapse to an ordinary space. Check whether
  both copies are intentional. This finding does not imply rejection.

The batch comparison covers only supplied documents with one nonblank
string name within the limit. Repeating a path repeats the check.
Two isolated Codex CLI versions (0.147.0 and 0.180.0-alpha.5.1)
rejected 65-character local names and listed normalized duplicates.
Both accepted a 4097-character description in this test.
[Plugin reports](https://github.com/openai/codex/issues/25996) can
involve additional prefixes or different limits. The check measures
the declared name only. It cannot predict plugin transformations.

### Check for Codex fields in the wrong file

A skill can appear in discovery even when its tool dependencies or display
name are absent. See [Codex #62717](https://github.com/openai/codex/issues/62717).
Use the optional placement check when authoring for Codex.

~~~sh
python skill_scope_check.py --frontmatter demo/SKILL.md --codex-fields --json
~~~

A `review-openai-yaml` finding points to a top-level `dependencies`,
`interface` or `policy` key. Keep the skill name and description in
`SKILL.md`. Review the corresponding sections in
[`agents/openai.yaml`](https://developers.openai.com/codex/skills/),
relative to the skill directory. For example, merge this mapping into
that file to specify a display name.

~~~yaml
interface:
  display_name: "Review test failures"
~~~

Preserve fields required by other tools. This opt-in review returns 1
even if the key is intentional. It never opens the companion file,
checks its values or changes either file. Nested keys are ignored.

In isolated tests with Codex CLI 0.147.0 and 0.180.0-alpha.5.1,
`skills/list` returned the test dependency and display name only when
placed in the companion file. Those responses did not expose the policy.
Discovery alone cannot establish invocation behavior or tool availability.

### Check agents/openai.yaml directly

With PyYAML installed, check each trusted metadata file explicitly:

~~~sh
python skill_scope_check.py --openai-yaml demo/agents/openai.yaml --json
~~~

Repeat --openai-yaml for multiple files. Use separately from --frontmatter.
With Codex CLI 0.147.0 and 0.180.0-alpha.5.1, a skill with the string
"false" for policy.allow_implicit_invocation still appeared in skills/list,
but the interface metadata disappeared. Use a YAML boolean instead:

~~~yaml
interface:
  display_name: "Build review"
policy:
  allow_implicit_invocation: false
~~~

The check reviews the three optional mappings interface, policy and
dependencies. Use nonblank strings for display_name, short_description,
default_prompt, icon_small, icon_large and brand_color. Quote string
values to avoid YAML type surprises. Use true or false for the invocation
flag. Each entry in dependencies.tools needs string type and value fields.
Optional description, transport and url are checked as strings too.

Findings include one-based lines and tool indices. Paths require --paths.
Field values are omitted. Exit 0 means clean, 1 means findings and 2
means the check could not run. Use regular UTF-8 files up to 64 KiB
without aliases. Duplicate known keys are flagged. Unknown fields are
ignored. This conservative authoring check does not verify URLs, icons,
tool availability, discovery or invocation behavior.

## Compare discovery with the rendered list

[Codex #19090](https://github.com/openai/codex/issues/19090) describes
skills that appear on disk but disappear from a session's available list.
To check all enabled names at once, run both commands with the same
trusted Codex installation, working directory and environment.

```sh
/opt/bin/codex debug prompt-input | python /tools/skill_scope_check.py --codex /opt/bin/codex --compare-prompt - --json
```

Or compare two private UTF-8 JSON captures offline. The registry file
must contain a skills/list response with exactly one workspace and no
discovery errors. Only one input can use stdin.

```sh
python skill_scope_check.py --input registry.json --compare-prompt prompt.json --names
```

The counts use distinct exact names. For example, if discovery enables
A and B while the prompt lists A and C, both totals are two. The report
shows one `missing` (B) and one `prompt_only` (C). `registry_duplicates`
counts names enabled at several distinct paths. `prompt_duplicates`
counts names listed more than once. Exit 0 means all four counts are
zero. Exit 1 signals differences. Exit 2 includes invalid inputs,
unsupported prompt layouts and incomplete discovery.

By default this comparison prints counts only. Use `--names` privately
to list affected names. It never prints paths or descriptions.
The comparison cannot verify which copy was selected, establish why
the lists differ or infer what a separate desktop session received.
Plugins, display policies and changing state between captures can also
cause differences. See the live mode and prompt format limits below.

### Require specific skills

A plugin skill can disappear from both lists while the lists still
agree. For a setup check like [Codex #37143](https://github.com/openai/codex/issues/37143),
supply the exact case-sensitive names you need, including any plugin prefix.

```sh
python skill_scope_check.py --input registry.json --compare-prompt prompt.json --expect-name review --expect-name docs:search --json
```

This replaces the bulk report with one row per request in command order,
numbered from 1. Registry states are `missing`, `disabled` (only disabled
copies), `enabled` and `ambiguous` (multiple enabled paths). Prompt states
are `missing`, `listed` and `ambiguous` (multiple entries). Exit 0 requires
one enabled path and one prompt entry for every requested name. Otherwise
expect exit 1, or 2 for invalid or incomplete input as above. Unrelated
differences do not affect the result. JSON adds an `ok` boolean per row.
Only `--names` includes names in the report. Command arguments can still
appear in process listings and shell history.

If a project depends on a repository skill, a user installation with
the same name can pass a name-only check. To check for a missing repo
entry (see [Codex #40458](https://github.com/openai/codex/issues/40458)),
require a scope as well.

```sh
python skill_scope_check.py --input registry.json --compare-prompt prompt.json --expect-name review --expect-scope repo --json
```

`--expect-scope` applies to every requested name. Choose `repo`, `user`,
`system` or `admin`. A single enabled path in a different registry scope
gives `wrong-scope` and exit 1. Multiple enabled paths remain ambiguous.
Conflicting scopes for one path and name give exit 2. Disabled copies cannot satisfy the
check. The prompt check still counts names only. A matching registry
scope does not prove which file a desktop session used.

## Check the description actually shown in a prompt

A registered skill may appear with shortened or absent descriptive text.
See [Codex #19679](https://github.com/openai/codex/issues/19679).
Check for a distinctive phrase near the end of the description.
Run in a trusted project with a CLI that supports debug prompt-input.

```sh
codex debug prompt-input | python /tools/skill_scope_check.py --prompt-input - --require-description demo "review exported charts" --json
```

Repeat --require-description NAME PHRASE to check several requirements
in order. The tool reports the one-based request number and state only.
Exit 0 requires every state to be visible. Exit 1 means at least one
name-missing, ambiguous-name, no-description or phrase-missing result.
Exit 2 includes invalid arguments, input over 16 MiB and unsupported
catalog layouts. A saved UTF-8 JSON file also works in place of the dash.
Keep captures private. Prompts may contain sensitive instructions, and
command arguments can appear in shell history. Use nonsecret phrases.

This offline mode checks literal case-sensitive substrings in the
developer message's Available skills list. It expects one skills_instructions
block and one-line bullets ending with a file reference. It ignores user
messages, paths and skill bodies. CLI output formats can change. Missing
text alone does not explain the cause or establish what a different
session sees. Use --codex separately to inspect discovery.

## Run locally

Download the release source ZIP, extract it and copy
`skill_scope_check.py` anywhere. Use Python 3.9+ with the standard library
for all modes except `--frontmatter`.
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

## Check a skill reference from a nested directory

From a checkout below the directory containing your instructions, run

```sh
python /tools/skill_scope_check.py --codex /opt/bin/codex --agents-file ../AGENTS.md --paths
```

For each literal `.agents/skills/demo/SKILL.md`, compare two interpretations
with the live registry. `origin` starts beside the specified document and
`cwd` starts in the current working directory. See [Codex #46688](https://github.com/openai/codex/issues/46688).
For example, `line 4 origin enabled cwd unlisted check` means the second
path has no registry entry. Clarify the base directory in the instructions
and use the registered absolute path when opening the skill.

Different candidate paths trigger exit 1 even if both are enabled. Identical
paths require an enabled entry. JSON includes `references` with line numbers,
states and a `flagged` boolean. Omit `--paths` to hide both paths.
Comparison uses native lexical paths without resolving aliases or opening
the referenced files. Unlisted files may exist. You choose the active
document. This check cannot determine which instructions Codex loaded.

Use a trusted regular UTF-8 file up to 1 MiB. Match standalone forward-slash
paths with optional `./` and a single directory of ASCII letters, digits,
underscores or hyphens. Examples in code blocks count too. Zero matches or
more than 1024 give exit 2. Requires live mode.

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
* Exit 0 means no flagged groups or references, 1 means review, 2 means incomplete
  scan or usage error. Check discovery errors, required fields, executable
  and file access. Limits include 16 MiB input or protocol output, 2 MiB
  per compared file and a 30 second live process timeout.

## When discovery fails

[Codex #13918](https://github.com/openai/codex/issues/13918) reports that
a UTF-8 byte order mark can look like missing YAML. To investigate in a
trusted local workspace, run

```sh
python /tools/skill_scope_check.py --codex /opt/bin/codex --diagnose --paths
```

Discovery errors still give **exit 2**. With this option you can see
overlaps in the partial list alongside one hint per discovery error
(`discovery_errors` in JSON). Remove `--paths` to hide file names.
Keep the output private. The tool does not print raw loader messages.

* `utf8-bom` or `unicode-bom` means check the encoding and save the
  document as UTF-8 without a BOM.
* For `check-opening` or `check-closing`, check for separate lines
  containing `---` before and after the YAML header.
* For `check-description`, provide a nonempty description in that header.
* `check-frontmatter`, `uninspected` or `loader-error` means review the
  document, access permissions and original Codex diagnostics manually.

These are hints based on specific English messages and file prefixes.
For recognized encoding and delimiter errors the tool reads at most
65,537 bytes of a regular SKILL.md at an absolute path. Use trusted
ancestors. Up to 256 discovery errors are supported per workspace.
The live diagnostic does no YAML parsing or automatic repair. Recheck after editing. A skill
silently omitted by the loader will have no diagnostic.


## Do the same skills fail twice?

[Codex #36755](https://github.com/openai/codex/issues/36755) reports
different failures across startups. From a trusted workspace, start
two consecutive app servers with forced discovery and compare errors.

```sh
python skill_scope_check.py --codex /opt/bin/codex --repeat-errors --json
```

To compare before and after a repair, use two private skills/list JSON
responses with one identical workspace path each. The offline mode
never opens paths mentioned inside the captures.

```sh
python skill_scope_check.py --input before.json --compare-errors after.json --paths
```

Each row tracks an exact path with errors in either run. Paths are
hidden unless requested. `listed` includes disabled entries. An
`error -> listed` transition means the registry returned that path
on the second run. `error -> absent` means it was neither returned
nor reported as an error. Renames or path spelling changes can yield
separate rows. A path both listed and failing in one snapshot is
ambiguous and rejected. Each snapshot supports up to 256 errors.

The hints `open-file-limit`, `access-denied` and `file-missing` also
appear in live `--diagnose`. They match selected English read errors.
Check system limits, permissions or availability accordingly. Other
messages may give `other`. Changing failures alone cannot establish
a cause. No raw messages are printed. Exit 0 means neither capture
reported errors. Exit 2 with rows means at least one incomplete
capture, even if every failure cleared. Exit 2 without rows indicates
a failed comparison. This mode does not check duplicate names.

## When the documents match

Two matching SKILL.md files can call different scripts. In a trusted
workspace with dedicated local skill directories, try

```sh
python /tools/skill_scope_check.py --codex /opt/bin/codex --compare --compare-tree
```

For each flagged group, this reads **all files** below every reported
skill directory, including hidden files, caches and disabled copies.
It compares exact relative names and SHA-256 digests. No script is run
by the comparison. Review the roots with `--paths` first. Avoid large,
sensitive or shared directories. Use stable trees with trusted ancestors.
Links, Windows reparse points and special files at or under the skill
directory, read failures and limits stop the scan with exit 2. The limit
per group is 10,000 entries and 128 MiB combined.

* `files` counts distinct relative file paths including SKILL.md.
* `partial` counts paths absent from at least one copy.
* `changed` counts paths whose bytes differ between copies containing
  that file. With three or more copies both categories can apply.
* Add `--paths` for the relative names in each category. File contents
  and digests are never printed. Empty directories, metadata, permissions
  and files outside these directories are excluded.

Run `python -m unittest -v` in the extracted folder. Tested on Windows
with Python 3.9, 3.11, 3.12 and 3.14 and live with Codex CLI 0.147.0 and 0.180.0-alpha.5.1.
MIT license.
