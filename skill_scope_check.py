"""Find duplicate enabled names and partial disables in Codex skills/list."""
import argparse
import json
import os
from pathlib import Path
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


def audit(message, paths=False, compare=False):
    result = message.get("result", message)
    require(isinstance(result, dict))
    data = result.get("data")
    require(isinstance(data, list) and data)
    output = []
    for index, item in enumerate(data):
        require(isinstance(item, dict) and item.get("errors") == [])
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
            if compare:
                findings[-1]["documents"] = compare_docs(sources)
        row = dict(index=index, entries=len(skills), findings=findings)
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

    call(1, "initialize", dict(clientInfo=dict(name="skill-scope-check", version="1.0.0")))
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--input", help="saved skills/list response, or - for stdin")
    group.add_argument("--codex", help="absolute trusted native executable for a live check here")
    parser.add_argument("--compare", action="store_true", help="compare live SKILL.md bytes")
    parser.add_argument("--paths", action="store_true", help="include local paths in output")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.compare and args.codex is None:
        parser.error("--compare requires --codex")
    try:
        if args.codex is not None:
            message = live(args.codex)
        elif args.input == "-":
            message = parse(sys.stdin.buffer.read(LIMIT + 1))
        else:
            with open(args.input, "rb") as stream:
                message = parse(stream.read(LIMIT + 1))
        rows = audit(message, args.paths, args.compare)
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
            for finding in row["findings"]:
                print(finding["kind"], ascii(finding["name"]), "enabled", finding["enabled"],
                      "disabled", finding["disabled"])
                if args.compare:
                    print("  SKILL.md", finding["documents"])
                for source in finding["sources"]:
                    print("  ", ascii(source["scope"]), "on" if source["enabled"] else "off",
                          ascii(source["path"]) if args.paths else "")
    return int(any(row["findings"] for row in rows))


if __name__ == "__main__":
    sys.exit(main())
