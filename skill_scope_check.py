"""Find duplicate enabled names and partial disables in Codex skills/list."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import threading


LIMIT = 16 * 1024 * 1024


def require(condition):
    if not condition:
        raise ValueError("incomplete or inconsistent skills/list response")


def unique(items):
    data = dict(items)
    require(len(items) == len(data))
    return data


def parse(raw):
    require(0 < len(raw) <= LIMIT)
    obj = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    require(isinstance(obj, dict) and "error" not in obj)
    return obj


def field(item, key):
    value = item.get(key)
    require(isinstance(value, str) and value.strip())
    return value


def compare_docs(sources):
    first = None
    same = True
    for name in sources:
        path = Path(name)
        require(path.is_absolute() and path.name == "SKILL.md" and path.is_file())
        with path.open("rb") as stream:
            data = stream.read(2 ** 21 + 1)
        require(len(data) <= 2 ** 21)
        if first is None:
            first = data
        elif first != data:
            same = False
    return "identical" if same else "different"


def regular_entry(path):
    info = path.lstat()
    require(not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT))
    require(stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode))
    return info


def compare_trees(sources, paths):
    # Track the number of trees containing each relative path and the
    # first digest. A partially present path can also have changed bytes.
    baseline = {}
    counts = {}
    changed = set()
    remaining = 128 * 1024 ** 2
    entries = 10000
    for name in sources:
        doc = Path(name)
        require(doc.is_absolute() and doc.name == "SKILL.md")
        require(stat.S_ISREG(regular_entry(doc).st_mode))
        root = doc.parent
        require(stat.S_ISDIR(regular_entry(root).st_mode))
        pending = [root]
        while pending:
            for path in pending.pop().iterdir():
                entries -= 1
                require(entries >= 0)
                info = regular_entry(path)
                if stat.S_ISDIR(info.st_mode):
                    pending.append(path)
                    continue
                remaining -= info.st_size
                require(remaining >= 0)
                digest = hashlib.sha256()
                read = 0
                with path.open("rb") as stream:
                    for block in iter(lambda: stream.read(65536), b""):
                        read += len(block)
                        require(read <= info.st_size)
                        digest.update(block)
                require(read == info.st_size)
                key = path.relative_to(root).as_posix()
                value = digest.digest()
                if baseline.setdefault(key, value) != value:
                    changed.add(key)
                counts[key] = counts.get(key, 0) + 1
    partial = sorted(key for key, count in counts.items() if count < len(sources))
    result = dict(files=len(counts), partial=len(partial), changed=len(changed))
    if paths:
        result.update(partial_paths=partial, changed_paths=sorted(changed))
    return result


def header_issue(path):
    if not path.is_absolute() or path.name != "SKILL.md":
        return "uninspected"
    try:
        if not stat.S_ISREG(regular_entry(path).st_mode):
            return "uninspected"
        with path.open("rb") as stream:
            data = stream.read(65537)
    except (ValueError, OSError):
        return "uninspected"
    if data.startswith(b"\xef\xbb\xbf"):
        return "utf8-bom"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "unicode-bom"
    lines = data.splitlines()
    if not lines or lines[0].rstrip() != b"---":
        return "check-opening"
    if len(data) <= 65536 and not any(line.rstrip() == b"---" for line in lines[1:]):
        return "check-closing"
    return "check-frontmatter"


def error_snapshot(message):
    result = message.get("result", message)
    require(isinstance(result, dict))
    data = result.get("data")
    require(isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict))
    row = data[0]
    skills, errors = row.get("skills"), row.get("errors")
    require(isinstance(skills, list) and isinstance(errors, list) and len(errors) <= 256)
    loaded, failed = set(), {}
    for skill in skills:
        require(isinstance(skill, dict) and isinstance(skill.get("enabled"), bool))
        field(skill, "name")
        field(skill, "scope")
        loaded.add(field(skill, "path"))
    for error in errors:
        require(isinstance(error, dict))
        path = field(error, "path")
        require(path not in loaded)
        failed.setdefault(path, set()).add(read_hint(field(error, "message")))
    return field(row, "cwd"), loaded, failed


def read_hint(message):
    if message == "missing field \x60description\x60":
        return "check-description"
    if message.startswith("failed to read file: "):
        reason = message[len("failed to read file: "):].lower()
        if reason.startswith("too many open files"):
            return "open-file-limit"
        if reason.startswith(("permission denied", "access is denied")):
            return "access-denied"
        if reason.startswith(("no such file or directory", "the system cannot find the file")):
            return "file-missing"
    return "other"


def compare_errors(before, after, paths):
    cwd, loaded, failed = error_snapshot(before)
    new_cwd, new_loaded, new_failed = error_snapshot(after)
    require(cwd == new_cwd)
    rows = []
    for path in sorted(failed.keys() | new_failed.keys()):
        row = {}
        for label, present, errors in (("before", loaded, failed), ("after", new_loaded, new_failed)):
            row[label] = "error" if path in errors else "listed" if path in present else "absent"
            if path in errors:
                row[label + "_hints"] = sorted(errors[path])
        if paths:
            row["path"] = path
        rows.append(row)
    return rows


def diagnostic(error, paths):
    require(isinstance(error, dict))
    name = field(error, "path")
    message = field(error, "message")
    if message == "missing field \x60description\x60":
        kind = "check-description"
    elif message.startswith(("missing YAML frontmatter", "failed to read file: invalid utf-8")):
        kind = header_issue(Path(name))
    else:
        hint = read_hint(message)
        kind = "loader-error" if hint == "other" else hint
    result = dict(kind=kind)
    if paths:
        result["path"] = name
    return result


REFERENCE = re.compile(
    r"""(?:^|[\s("'<>\x60])(?:\./)?(\.agents/skills/[A-Za-z0-9_-]+/SKILL\.md)"""
    r"""(?=$|[\s)"'<>\x60]|[.,!?:;](?![\w/]))"""
)


def references(filename, cwd, skills, paths):
    doc = Path(os.path.abspath(filename))
    require(Path(cwd).is_absolute() and stat.S_ISREG(regular_entry(doc).st_mode))
    with doc.open("rb") as stream:
        data = stream.read(1048577)
    require(len(data) <= 1048576)
    registry = {}
    for skill in skills:
        key = Path(skill["path"])
        require(key.is_absolute())
        state = "enabled" if skill["enabled"] else "disabled"
        require(registry.setdefault(key, state) == state)
    checks = []
    for number, line in enumerate(data.decode("utf-8-sig").splitlines(), 1):
        for match in REFERENCE.finditer(line):
            require(len(checks) < 1024)
            origin = doc.parent / match[1]
            local = Path(cwd) / match[1]
            status = registry.get(origin, "unlisted")
            item = dict(line=number, origin=status, cwd=registry.get(local, "unlisted"),
                        flagged=origin != local or status != "enabled")
            if paths:
                item.update(origin_path=str(origin), cwd_path=str(local))
            checks.append(item)
    require(checks)
    return checks


def audit(message, paths=False, compare=False, tree=False, diagnose=False, agents_file=None):
    result = message.get("result", message)
    require(isinstance(result, dict))
    data = result.get("data")
    require(isinstance(data, list) and data)
    output = []
    for index, item in enumerate(data):
        require(isinstance(item, dict) and isinstance(item.get("errors"), list))
        errors = item["errors"]
        require(not errors or (diagnose and len(errors) <= 256))
        cwd = field(item, "cwd")
        skills = item.get("skills")
        require(isinstance(skills, list))
        groups = {}
        for skill in skills:
            require(isinstance(skill, dict))
            name = field(skill, "name")
            path = field(skill, "path")
            scope = field(skill, "scope")
            enabled = skill.get("enabled")
            require(isinstance(enabled, bool))
            sources = groups.setdefault(name, {})
            entry = dict(scope=scope, enabled=enabled)
            if paths:
                entry["path"] = path
            require(path not in sources or sources[path] == entry)
            sources[path] = entry
        findings = []
        for name, sources in sorted(groups.items()):
            active = sum(source["enabled"] for source in sources.values())
            if len(sources) < 2 or not active:
                continue
            findings.append(dict(name=name, enabled=active, disabled=len(sources) - active,
                                 kind="multiple-enabled" if active > 1 else "partial-disable",
                                 sources=[sources[p] for p in sorted(sources)]))
            if tree:
                findings[-1]["tree"] = compare_trees(sources, paths)
            if compare:
                findings[-1]["documents"] = compare_docs(sources)
        row = dict(index=index, entries=len(skills), findings=findings)
        if agents_file is not None:
            row["references"] = references(agents_file, cwd, skills, paths)
        if diagnose:
            row["discovery_errors"] = [diagnostic(error, paths) for error in errors]
        if paths:
            row["cwd"] = cwd
        output.append(row)
    return output


def query(process, cwd):
    remaining = LIMIT

    def send(message):
        process.stdin.write(json.dumps(message).encode() + b"\n")
        process.stdin.flush()

    def call(number, method, params):
        nonlocal remaining
        send(dict(id=number, method=method, params=params))
        while remaining:
            line = process.stdout.readline(remaining + 1)
            require(line and len(line) <= remaining)
            remaining -= len(line)
            message = parse(line)
            if message.get("id") == number and "method" not in message:
                require("result" in message)
                return message
        raise ValueError("response limit exceeded")

    call(1, "initialize", dict(clientInfo=dict(name="skill-scope-check", version="1.2.0")))
    send(dict(method="initialized"))
    response = call(2, "skills/list", dict(cwds=[cwd], forceReload=True))
    result = response["result"]
    require(isinstance(result, dict))
    rows = result.get("data")
    require(isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict))
    require(os.path.normcase(field(rows[0], "cwd")) == os.path.normcase(cwd))
    return response


def live(exe):
    binary = Path(exe)
    require(binary.is_absolute() and binary.is_file())
    if os.name == "nt":
        require(binary.suffix.lower() == ".exe")
    with subprocess.Popen([str(binary), "app-server"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        timer = threading.Timer(30, process.kill)
        timer.start()
        try:
            result = query(process, os.getcwd())
            process.stdin.close()
            require(process.wait() == 0)
            return result
        finally:
            timer.cancel()
            if process.poll() is None:
                process.kill()


def prompt_catalog(raw):
    require(0 < len(raw) <= LIMIT)
    messages = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    require(isinstance(messages, list))
    sections = []
    for item in messages:
        require(isinstance(item, dict))
        if item.get("type") != "message" or item.get("role") != "developer":
            continue
        require(isinstance(item.get("content"), list))
        for block in item["content"]:
            require(isinstance(block, dict))
            if block.get("type") != "input_text":
                continue
            text = block.get("text")
            require(isinstance(text, str))
            if "<skills_instructions>" not in text:
                continue
            require(text.count("<skills_instructions>") == 1)
            body, end, _ = text.partition("<skills_instructions>")[2].partition("</skills_instructions>")
            require(end)
            lines = body.splitlines()
            heading = "### Available skills"
            require(lines.count(heading) == 1)
            sections.append(lines[lines.index(heading) + 1:])
    require(len(sections) == 1)
    catalog = {}
    for line in sections[0]:
        if not line.strip():
            continue
        if line.startswith("#"):
            break
        require(line.startswith("- ") and line.endswith(")"))
        info, sep, path = line[2:-1].partition(" (file: ")
        require(sep and path and " (file: " not in path)
        name, colon, desc = info.partition(": ")
        if not colon:
            require(info.endswith(":"))
            name = info[:-1]
        require(name)
        catalog.setdefault(name, []).append(desc)
    require(catalog)
    return catalog


def compare_prompt(message, raw, names=False, expected=None, expected_scope=None):
    rows = audit(message)
    require(len(rows) == 1)
    skills = message.get("result", message)["data"][0]["skills"]
    enabled = {}
    wrong_scope = set()
    for skill in skills:
        if skill["enabled"]:
            enabled.setdefault(skill["name"], set()).add(skill["path"])
            if expected_scope and skill["scope"] != expected_scope:
                wrong_scope.add(skill["name"])
    catalog = prompt_catalog(raw)
    if expected:
        known = {skill["name"] for skill in skills}
        checks = []
        for number, name in enumerate(expected, 1):
            require(name.strip())
            paths = len(enabled.get(name, ()))
            entries = len(catalog.get(name, ()))
            registry = "disabled" if name in known else "missing"
            if paths:
                registry = "enabled" if paths == 1 else "ambiguous"
                if paths == 1 and name in wrong_scope:
                    registry = "wrong-scope"
            rendered = "missing" if not entries else "listed" if entries == 1 else "ambiguous"
            row = dict(request=number, registry=registry, prompt=rendered,
                       ok=registry == "enabled" and entries == 1)
            if names:
                row["name"] = name
            checks.append(row)
        return checks, int(any(not row["ok"] for row in checks))
    groups = {
        "missing": enabled.keys() - catalog.keys(),
        "prompt_only": catalog.keys() - enabled.keys(),
        "registry_duplicates": {key for key, paths in enabled.items() if len(paths) > 1},
        "prompt_duplicates": {key for key, values in catalog.items() if len(values) > 1},
    }
    result = dict(enabled_names=len(enabled), rendered_names=len(catalog))
    for key, group in groups.items():
        result[key] = {"count": len(group)}
        if names:
            result[key]["names"] = sorted(group)
    return result, int(any(groups.values()))


def prompt_checks(raw, requests):
    catalog = prompt_catalog(raw)
    rows = []
    for number, (name, marker) in enumerate(requests, 1):
        require(name.strip() and marker.strip())
        matches = catalog.get(name, [])
        if not matches:
            state = "name-missing"
        elif len(matches) > 1:
            state = "ambiguous-name"
        elif not matches[0].strip():
            state = "no-description"
        elif marker in matches[0]:
            state = "visible"
        else:
            state = "phrase-missing"
        rows.append(dict(request=number, state=state))
    return rows


def check_header(filename, yaml, codex_fields=False, *, names=None, index=1):
    path = Path(filename)
    require(stat.S_ISREG(regular_entry(path).st_mode))
    with path.open("rb") as stream:
        data = stream.read(65537)
    match = re.match(rb"---\r?\n(.*?)^---\r?$", data[:65536], re.M | re.S)
    if not match or (match.end() == 65536 and data[65536:65537] not in (b"", b"\n")):
        return [{"issue": "header-missing-or-too-long"}]
    try:
        root = yaml.compose(match[1].decode("utf-8"), Loader=yaml.SafeLoader)
    except (yaml.YAMLError, UnicodeError, RecursionError):
        return [{"issue": "invalid-yaml"}]
    prefix = "tag:yaml.org,2002:"
    if not isinstance(root, yaml.MappingNode) or root.tag != prefix + "map":
        return [{"issue": "expected-mapping"}]
    seen = set()
    problems = []
    candidates = []
    for key, value in root.value:
        line = key.start_mark.line + 2
        if not isinstance(key, yaml.ScalarNode) or key.tag != prefix + "str":
            problems.append(dict(issue="unsupported-key", line=line))
            continue
        field_name = key.value
        if field_name == "name":
            candidates.append((line, value))
        if field_name in seen:
            problems.append(dict(issue="duplicate-key", line=line))
        seen.add(field_name)
        if codex_fields and field_name in ("dependencies", "interface", "policy"):
            problems.append(dict(issue="review-openai-yaml", field=field_name, line=line))
        if field_name not in ("name", "description"):
            continue
        if not isinstance(value, yaml.ScalarNode) or value.tag != prefix + "str":
            kind = next((t for t in ("bool", "int", "float", "null", "seq", "map", "timestamp")
                         if value.tag == prefix + t), "other")
            problems.append(dict(issue="expected-string", line=line, field=field_name, actual=kind))
        elif not value.value.strip():
            problems.append(dict(issue="blank", line=line, field=field_name))
    if names is not None and len(candidates) == 1:
        line, node = candidates[0]
        if isinstance(node, yaml.ScalarNode) and node.tag == prefix + "str":
            normalized = " ".join(node.value.split())
            if len(normalized) > 64:
                problems.append(dict(issue="name-too-long", line=line, field="name",
                                     actual=len(normalized), limit=64))
            elif normalized:
                first = names.setdefault(normalized, index)
                if first != index:
                    problems.append(dict(issue="same-name", line=line, field="name",
                                         first_index=first))
    for key in ("name", "description"):
        if key not in seen:
            problems.append(dict(issue="missing", field=key))
    return problems


def check_sidecar(filename, yaml):
    path = Path(filename)
    require(stat.S_ISREG(regular_entry(path).st_mode))
    with path.open("rb") as stream:
        data = stream.read(65537)
    if len(data) > 65536:
        return [{"issue": "sidecar-too-large"}]
    try:
        text = data.decode("utf-8")
        if any(isinstance(token, yaml.tokens.AliasToken) for token in yaml.scan(text)):
            return [{"issue": "unsupported-alias"}]
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except (yaml.YAMLError, UnicodeError, RecursionError):
        return [{"issue": "invalid-yaml"}]
    problems = []
    prefix = "tag:yaml.org,2002:"

    def issue(code, field, node):
        problems.append(dict(issue=code, field=field,
                             line=node.start_mark.line + 1 if node else 1))

    def mapping(node, field, known):
        if not isinstance(node, yaml.MappingNode) or node.tag != prefix + "map":
            issue("expected-mapping", field, node)
            return {}
        result = {}
        for key, value in node.value:
            if not isinstance(key, yaml.ScalarNode) or key.tag != prefix + "str":
                issue("unsupported-key", field, key)
            elif key.value in known:
                if key.value in result:
                    issue("duplicate-key", field + "." + key.value, key)
                result[key.value] = value
        return result

    def strings(fields, parent):
        for key, node in fields.items():
            if not isinstance(node, yaml.ScalarNode) or node.tag != prefix + "str":
                issue("expected-string", parent + "." + key, node)
            elif not node.value.strip():
                issue("blank", parent + "." + key, node)

    sections = mapping(root, "document", {"interface", "policy", "dependencies"})
    if "interface" in sections:
        keys = {"display_name", "short_description", "default_prompt",
                "icon_small", "icon_large", "brand_color"}
        strings(mapping(sections["interface"], "interface", keys), "interface")
    if "policy" in sections:
        key = "allow_implicit_invocation"
        value = mapping(sections["policy"], "policy", {key}).get(key)
        if value is not None and not (isinstance(value, yaml.ScalarNode)
                                      and value.tag == prefix + "bool"
                                      and value.value.lower() in ("true", "false")):
            issue("expected-boolean", "policy." + key, value)
    if "dependencies" in sections:
        tools = mapping(sections["dependencies"], "dependencies", {"tools"}).get("tools")
        if tools is not None:
            if not isinstance(tools, yaml.SequenceNode) or tools.tag != prefix + "seq":
                issue("expected-list", "dependencies.tools", tools)
            else:
                for index, tool in enumerate(tools.value, 1):
                    field = f"dependencies.tools[{index}]"
                    keys = {"type", "value", "description", "transport", "url"}
                    values = mapping(tool, field, keys)
                    if isinstance(tool, yaml.MappingNode):
                        for key in ("type", "value"):
                            if key not in values:
                                issue("missing", field + "." + key, tool)
                        strings(values, field)
    return problems


def headers(args):
    try:
        import yaml
    except ImportError:
        print("YAML checks require PyYAML. See README for installation.", file=sys.stderr)
        return 2
    rows = []
    names = {} if args.codex_names else None
    for index, filename in enumerate(args.frontmatter or args.openai_yaml, 1):
        if args.openai_yaml:
            issues = check_sidecar(filename, yaml)
        else:
            issues = check_header(filename, yaml, args.codex_fields, names=names, index=index)
        row = dict(index=index, findings=issues)
        if args.paths:
            row["path"] = filename
        rows.append(row)
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        for row in rows:
            print("File", row["index"], "findings", len(row["findings"]),
                  ascii(row["path"]) if args.paths else "")
            for item in row["findings"]:
                print(" ", item["issue"], item.get("field", ""), item.get("actual", ""),
                      "line " + str(item["line"]) if "line" in item else "")
                if "first_index" in item:
                    print("    First seen in file", item["first_index"])
    return int(any(row["findings"] for row in rows))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--openai-yaml", action="append", metavar="FILE",
                       help="check selected agents/openai.yaml field types")
    group.add_argument("--frontmatter", action="append", metavar="FILE",
                       help="check SKILL.md field types with PyYAML, repeatable")
    parser.add_argument("--codex-names", action="store_true",
                        help="check normalized name length and duplicates across --frontmatter inputs")
    parser.add_argument("--codex-fields", action="store_true",
                        help="flag top-level Codex sidecar fields in --frontmatter files")
    group.add_argument("--input", help="saved skills/list response, or - for stdin")
    group.add_argument("--prompt-input", help="saved Codex debug prompt-input JSON, or - for stdin")
    parser.add_argument("--require-description", nargs=2, action="append", metavar=("NAME", "PHRASE"),
                        help="check a literal phrase in one rendered skill description, repeatable")
    group.add_argument("--codex", help="absolute trusted native executable for a live check here")
    parser.add_argument("--compare-prompt", metavar="FILE",
                        help="compare enabled registry names with debug prompt-input JSON or -")
    parser.add_argument("--expect-name", action="append", metavar="NAME",
                        help="check only these exact names with --compare-prompt, repeatable")
    parser.add_argument("--expect-scope", choices=("repo", "user", "system", "admin"),
                        help="require this registry scope for every --expect-name")
    parser.add_argument("--names", action="store_true", help="show names in prompt comparison")
    parser.add_argument("--agents-file", help="check literal skill references against live registry")
    parser.add_argument("--diagnose", action="store_true", help="inspect live skill discovery errors")
    parser.add_argument("--compare-errors", metavar="FILE", help="compare --input with a later skills/list capture")
    parser.add_argument("--repeat-errors", action="store_true", help="compare two fresh --codex discovery runs")
    parser.add_argument("--compare-tree", action="store_true", help="compare all live skill files")
    parser.add_argument("--compare", action="store_true", help="compare live SKILL.md bytes")
    parser.add_argument("--paths", action="store_true", help="include local paths in output")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.repeat_errors and (args.codex is None or args.compare_prompt is not None or args.diagnose
                               or args.compare or args.compare_tree or args.agents_file is not None):
        parser.error("use --repeat-errors alone with --codex")
    if args.compare_errors is not None and (args.input is None or args.compare_prompt is not None
                                            or args.input == args.compare_errors == "-"):
        parser.error("--compare-errors requires --input and two distinct input streams")
    if args.codex_names and not args.frontmatter:
        parser.error("--codex-names requires --frontmatter")
    if args.codex_fields and not args.frontmatter:
        parser.error("--codex-fields requires --frontmatter")
    if (args.frontmatter or args.openai_yaml) and args.compare_prompt is not None:
        parser.error("--compare-prompt requires --input or --codex")
    if (args.agents_file is not None or args.diagnose or args.compare or args.compare_tree) and args.codex is None:
        parser.error("diagnostics and comparisons require --codex")
    if args.expect_scope and not args.expect_name:
        parser.error("--expect-scope requires --expect-name")
    if (args.names or args.expect_name) and args.compare_prompt is None:
        parser.error("--names or --expect-name requires --compare-prompt")
    if args.compare_prompt is not None:
        if (args.prompt_input is not None or args.agents_file is not None or args.diagnose
                or args.compare or args.compare_tree or args.paths):
            parser.error("use --compare-prompt alone with --input or --codex")
        if args.input == args.compare_prompt == "-":
            parser.error("only one input can use stdin")
    if (args.prompt_input is not None) != bool(args.require_description):
        parser.error("use --prompt-input with --require-description")
    try:
        if args.frontmatter or args.openai_yaml:
            return headers(args)
        if args.prompt_input is not None:
            if args.prompt_input == "-":
                raw = sys.stdin.buffer.read(LIMIT + 1)
            else:
                with open(args.prompt_input, "rb") as stream:
                    raw = stream.read(LIMIT + 1)
            checks = prompt_checks(raw, args.require_description)
            if args.json:
                print(json.dumps(checks, indent=2))
            else:
                for check in checks:
                    print("Request", check["request"], check["state"])
            return int(any(check["state"] != "visible" for check in checks))
        if args.codex is not None:
            message = live(args.codex)
        elif args.input == "-":
            message = parse(sys.stdin.buffer.read(LIMIT + 1))
        else:
            with open(args.input, "rb") as stream:
                message = parse(stream.read(LIMIT + 1))
        if args.compare_errors is not None or args.repeat_errors:
            if args.repeat_errors:
                after = live(args.codex)
            elif args.compare_errors == "-":
                after = parse(sys.stdin.buffer.read(LIMIT + 1))
            else:
                with open(args.compare_errors, "rb") as stream:
                    after = parse(stream.read(LIMIT + 1))
            changes = compare_errors(message, after, args.paths)
            if args.json:
                print(json.dumps(changes, indent=2))
            else:
                print("Paths with errors", len(changes))
                for row in changes:
                    print(row["before"], *row.get("before_hints", []), "->",
                          row["after"], *row.get("after_hints", []),
                          ascii(row["path"]) if args.paths else "")
            return 2 if changes else 0
        if args.compare_prompt is not None:
            if args.compare_prompt == "-":
                raw = sys.stdin.buffer.read(LIMIT + 1)
            else:
                with open(args.compare_prompt, "rb") as stream:
                    raw = stream.read(LIMIT + 1)
            result, code = compare_prompt(message, raw, args.names, args.expect_name, args.expect_scope)
            if args.json:
                print(json.dumps(result, indent=2))
            elif args.expect_name:
                for check in result:
                    print("Request", check["request"], "registry", check["registry"],
                          "prompt", check["prompt"], *([ascii(check["name"])] if args.names else []))
            else:
                for label, value in result.items():
                    if isinstance(value, dict):
                        print(label, value["count"])
                        for name in value.get("names", []):
                            print(" ", ascii(name))
                    else:
                        print(label, value)
            return code
        rows = audit(message, args.paths, args.compare, args.compare_tree, args.diagnose, args.agents_file)
    except (ValueError, OSError, RecursionError, subprocess.SubprocessError):
        print("Cannot complete scan. Check executable, input, discovery errors and limits.",
              file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        for row in rows:
            print("Workspace", row["index"], "entries", row["entries"],
                  "findings", len(row["findings"]))
            if args.paths:
                print(ascii(row["cwd"]))
            for ref in row.get("references", []):
                print("line", ref["line"], "origin", ref["origin"], "cwd", ref["cwd"],
                      "check" if ref["flagged"] else "ok")
                if args.paths:
                    print("  ", ascii(ref["origin_path"]), ascii(ref["cwd_path"]))
            for error in row.get("discovery_errors", []):
                print("incomplete", error["kind"], ascii(error["path"]) if args.paths else "")
            for finding in row["findings"]:
                print(finding["kind"], ascii(finding["name"]), "enabled", finding["enabled"],
                      "disabled", finding["disabled"])
                if args.compare_tree:
                    tree = finding["tree"]
                    print("  files", tree["files"], "partial", tree["partial"], "changed", tree["changed"])
                    if args.paths:
                        for key in ("partial_paths", "changed_paths"):
                            for path in tree[key]:
                                print("  ", key, ascii(path))
                if args.compare:
                    print("  SKILL.md", finding["documents"])
                for source in finding["sources"]:
                    print("  ", ascii(source["scope"]), "on" if source["enabled"] else "off",
                          ascii(source["path"]) if args.paths else "")
    if any(row.get("discovery_errors") for row in rows):
        return 2
    return int(any(row["findings"] or any(r["flagged"] for r in row.get("references", []))
                   for row in rows))


if __name__ == "__main__":
    sys.exit(main())
