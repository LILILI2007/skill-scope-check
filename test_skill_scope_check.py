import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

import skill_scope_check as check


def skill(path, enabled=True, name="demo"):
    return dict(name=name, path=path, scope="user", enabled=enabled)


def workspace(*skills):
    return dict(cwd="/private", skills=list(skills), errors=[])


def response(*skills):
    return dict(data=[workspace(*skills)])


class Scope(unittest.TestCase):
    def cli(self, status, obj, *args):
        data = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        proc = subprocess.run([sys.executable, "-I", check.__file__, "--input", "-", *args],
                              input=data, capture_output=True)
        self.assertEqual(proc.returncode, status, proc.stderr)
        self.assertNotIn(b"Traceback", proc.stderr)
        return proc.stdout

    def prompt(self, lines, expected, *args, role="developer"):
        text = "<skills_instructions>\n### Available skills\n" + lines + "\n</skills_instructions>"
        msg = dict(type="message", role=role, content=[dict(type="input_text", text=text)])
        proc = subprocess.run([sys.executable, "-I", check.__file__, "--prompt-input", "-",
                               "--json", *args], input=json.dumps([msg]).encode(), capture_output=True)
        self.assertEqual(proc.returncode, expected, proc.stderr)
        self.assertNotIn(b"private", proc.stdout + proc.stderr)
        return json.loads(proc.stdout) if proc.stdout else None

    def compare_catalog(self, status, registry, lines, *args):
        text = "<skills_instructions>\n### Available skills\n" + lines + "\n</skills_instructions>"
        msg = dict(type="message", role="developer", content=[dict(type="input_text", text=text)])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "catalog.json"
            path.write_bytes(json.dumps([msg]).encode())
            out = self.cli(status, registry, "--compare-prompt", path, "--json", *args)
            self.assertNotIn(b"/private", out)
            return json.loads(out) if out else None

    def test_expected_missing_both(self):
        rows = self.compare_catalog(1, response(skill("a")), "- demo: (file: a)",
                                    "--expect-name", "Demo")
        self.assertEqual(rows, [dict(request=1, registry="missing", prompt="missing", ok=False)])

    def test_expected_plugin_ignores_unrelated(self):
        data = response(skill("a", True, "pkg:demo"), skill("b", False, "pkg:demo"), skill("c"))
        rows = self.compare_catalog(0, data, "- pkg:demo: (file: a)", "--expect-name", "pkg:demo")
        self.assertEqual(rows, [dict(request=1, registry="enabled", prompt="listed", ok=True)])

    def test_expected_disabled_and_missing(self):
        data = response(skill("a", False), skill("b", True, "other"))
        rows = self.compare_catalog(1, data, "- demo: (file: a)\n- extra: (file: c)",
                                    "--expect-name", "demo", "--expect-name", "other",
                                    "--expect-name", "extra", "--names")
        self.assertEqual([(r["name"], r["registry"], r["prompt"]) for r in rows],
                         [("demo", "disabled", "listed"), ("other", "enabled", "missing"),
                          ("extra", "missing", "listed")])
        self.assertFalse(any(r["ok"] for r in rows))

    def test_expected_duplicate(self):
        rows = self.compare_catalog(1, response(skill("a"), skill("b")),
                                    "- demo: (file: a)\n- demo: (file: b)", "--expect-name", "demo")
        self.assertEqual(rows, [dict(request=1, registry="ambiguous", prompt="ambiguous", ok=False)])

    def test_expected_scope(self):
        args = ["--expect-name", "demo", "--expect-scope", "repo"]
        line = "- demo: (file: a)"
        repo = dict(skill("a"), scope="repo")
        self.compare_catalog(0, response(repo, skill("b", False)), line, *args)
        wrong = self.compare_catalog(1, response(skill("b"), dict(repo, enabled=False)),
                                     line, *args)
        self.assertEqual(wrong, [dict(request=1, registry="wrong-scope", prompt="listed",
                                      ok=False)])
        rows = self.compare_catalog(1, response(repo, skill("b")), line, *args)
        self.assertEqual(rows[0]["registry"], "ambiguous")
        self.compare_catalog(2, response(repo, skill("a")), line, *args)

    def test_scope_requires_name(self):
        self.compare_catalog(2, response(), "- demo: (file: a)", "--expect-scope", "repo")

    def test_expected_invalid(self):
        self.cli(2, response(), "--expect-name", "demo")
        self.compare_catalog(2, response(), "- demo: (file: a)", "--expect-name", " ")

    def test_catalog_matches(self):
        registry = response(skill("/private/a"), skill("/private/b", False, "other"))
        row = self.compare_catalog(0, registry, "- demo: (file: /private/doc)")
        self.assertEqual(row["enabled_names"], 1)
        self.assertEqual(row["missing"], {"count": 0})

    def test_catalog_equal_counts(self):
        row = self.compare_catalog(1, response(skill("x")), "- secret: (file: y)")
        self.assertEqual(row["missing"]["count"], 1)
        self.assertEqual(row["prompt_only"]["count"], 1)
        self.assertNotIn("secret", str(row))

    def test_catalog_duplicates(self):
        row = self.compare_catalog(1, response(skill("x"), skill("y")),
                                   "- demo: (file: x)\n- demo: (file: y)", "--names")
        self.assertEqual(row["prompt_duplicates"]["names"], ["demo"])
        self.assertEqual(row["registry_duplicates"]["names"], ["demo"])

    def test_catalog_disabled(self):
        row = self.compare_catalog(1, response(skill("x", False)),
                                   "- demo: (file: x)", "--names")
        self.assertEqual(row["prompt_only"]["names"], ["demo"])

    def test_catalog_repeated_path(self):
        self.compare_catalog(0, response(skill("x"), skill("x")), "- demo: (file: x)")

    def test_catalog_invalid(self):
        self.compare_catalog(2, dict(data=[workspace(), workspace()]), "- a: (file: x)")
        self.compare_catalog(2, response(skill("x")), "bad")
        self.compare_catalog(2, dict(data=[dict(workspace(), errors=[{}])]), "- a: (file: x)")

    def test_catalog_options(self):
        self.cli(2, response(), "--compare-prompt", "-")
        self.cli(2, response(), "--names")
        self.cli(2, response(), "--compare-prompt", "x", "--paths")

    def test_description_visible(self):
        rows = self.prompt("- plugin:tool: 中文 private (file: /private/a)", 0,
                           "--require-description", "plugin:tool", "中文")
        self.assertEqual(rows, [dict(request=1, state="visible")])

    def test_description_only(self):
        rows = self.prompt("- demo: intro (file: /private/demo)\n- b: (file: b)", 1,
                           "--require-description", "demo", "private",
                           "--require-description", "b", "intro",
                           "--require-description", "other", "intro")
        self.assertEqual([r["state"] for r in rows],
                         ["phrase-missing", "no-description", "name-missing"])

    def test_description_duplicate(self):
        rows = self.prompt("- a: private (file: a)\n- a: private (file: b)", 1,
                           "--require-description", "a", "private")
        self.assertEqual(rows[0]["state"], "ambiguous-name")

    def test_description_wrong_role(self):
        self.prompt("- a: private (file: a)", 2, "--require-description", "a", "private",
                    role="user")

    def test_description_unknown_format(self):
        for text in ("", "private", "- a: private", "- a: x (file: aa) (file: bb)"):
            self.prompt(text, 2, "--require-description", "a", "private")

    def test_description_args(self):
        self.prompt("- a: private (file: a)", 2)
        self.cli(2, response(), "--require-description", "a", "private")


    def test_hidden(self):
        a = dict(skill("/one"), description="private")
        raw = self.cli(1, dict(result=response(a, skill("/two"))), "--json")
        for key in (b"/one", b"/two", b"private"):
            self.assertNotIn(key, raw)
        self.assertEqual(json.loads(raw)[0]["findings"][0]["kind"], "multiple-enabled")

    def test_partial(self):
        out = self.cli(1, response(skill("/one"), skill("/two", False)), "--paths")
        for value in (b"partial-disable", b"/one", b"/two", b"/private"):
            self.assertIn(value, out)

    def test_all_disabled(self):
        self.cli(0, response(skill("x", False), skill("y", False)))

    def test_disabled_count(self):
        data = response(skill("b"), skill("a", False), skill("c"))
        finding = check.audit(data)[0]["findings"][0]
        self.assertEqual((finding["enabled"], finding["disabled"]), (2, 1))

    def test_exact_name(self):
        self.cli(0, response(skill("a"), skill("b", name="Demo")))

    def test_repetition(self):
        self.cli(0, response(skill("x"), skill("x")))

    def test_inconsistent(self):
        self.cli(2, response(skill("a"), skill("a", False)))

    def test_separate(self):
        self.cli(0, dict(data=[workspace(skill("a")), workspace(skill("b"))]))

    def test_error(self):
        data = response()
        data["data"][0]["errors"].append({"message": "bad"})
        self.cli(2, data)

    def test_enabled(self):
        for value in ("true", 1, None):
            self.cli(2, response(skill("a", value)))

    def test_malformed(self):
        for raw in (b"{", b'{"error":{}}', b'{"data":[]}', b'\xff'):
            self.cli(2, raw)

    def test_duplicate_keys(self):
        with self.assertRaises(ValueError):
            check.parse(b'{"data":1,"data":2}')

    def test_compare_not_offline(self):
        self.cli(2, response(), "--compare")

    def test_compare(self):
        with tempfile.TemporaryDirectory() as folder:
            a, b = [Path(folder, name, "SKILL.md") for name in ("a", "b")]
            for path in (a, b):
                path.parent.mkdir()
                path.write_bytes(b"one")
            data = response(skill(str(a)), skill(str(b)))
            for content, expected in ((b"one", "identical"), (b"two", "different")):
                b.write_bytes(content)
                result = check.audit(data, compare=True)[0]["findings"][0]
                self.assertEqual(result["documents"], expected)
            b.write_bytes(b"a" * (2 ** 21 + 1))
            with self.assertRaises(ValueError):
                check.audit(data, compare=True)

    def roots(self, n=2):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        docs = [Path(folder.name, str(i), "SKILL.md") for i in range(n)]
        for doc in docs:
            doc.parent.mkdir()
            doc.write_bytes(b"same")
        return docs

    def test_tree_same(self):
        docs = self.roots()
        for doc in docs:
            doc.with_name(".hidden").write_bytes(b"x" * 70000)
        self.assertEqual(check.compare_trees(docs, False), dict(files=2, changed=0, partial=0))

    def test_tree_three(self):
        docs = self.roots(3)
        for i, doc in enumerate(docs[:2]):
            folder = doc.parent / "scripts"
            folder.mkdir()
            (folder / "test.py").write_bytes(bytes([i]))
        report = check.compare_trees(docs, True)
        self.assertEqual(report["changed_paths"], ["scripts/test.py"])
        self.assertEqual(report["partial_paths"], report["changed_paths"])

    def test_tree_redaction(self):
        docs = self.roots()
        docs[0].with_name("private").write_bytes(b"private")
        data = response(*(skill(str(doc)) for doc in docs))
        result = check.audit(data, compare=True, tree=True)
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(result[0]["findings"][0]["tree"]["partial"], 1)

    def test_tree_reparse(self):
        from unittest.mock import patch
        with patch.object(Path, "lstat", return_value=SimpleNamespace(st_file_attributes=1024)):
            with self.assertRaises(ValueError):
                check.regular_entry(Path("example"))

    def test_tree_limit(self):
        from unittest.mock import patch
        docs = self.roots()
        original = check.regular_entry

        def oversized(path):
            if path == docs[0]:
                return SimpleNamespace(st_mode=0o100644, st_size=129 * 1024 ** 2)
            return original(path)

        with patch.object(check, "regular_entry", oversized):
            with self.assertRaises(ValueError):
                check.compare_trees(docs, False)

    def test_tree_offline(self):
        self.cli(2, response(), "--compare-tree")


    def test_transitions(self):
        before = response(skill("e"))
        after = response(skill("c", False))
        before["data"][0]["errors"] = [dict(path=p, message="private") for p in "abc"]
        after["data"][0]["errors"] = [dict(path=p, message="private") for p in "ade"]
        rows = check.compare_errors(before, after, False)
        self.assertEqual([(r["before"], r["after"]) for r in rows],
                         [("error", "error"), ("error", "absent"), ("error", "listed"),
                          ("absent", "error"), ("listed", "error")])
        self.assertNotIn("private", str(rows))
        self.assertNotIn("path", str(rows))

    def test_read_hints(self):
        for reason, expected in [("Too many open files (os error 24)", "open-file-limit"),
                                 ("Permission denied", "access-denied"),
                                 ("No such file or directory", "file-missing"),
                                 ("unknown (os error 24)", "loader-error")]:
            err = dict(path="private", message="failed to read file: " + reason)
            self.assertEqual(check.diagnostic(err, False), dict(kind=expected))

    def test_error_capture(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "after.json"
            args = ["--compare-errors", str(path), "--json"]
            path.write_text(json.dumps(response()))
            self.assertEqual(json.loads(self.cli(0, response(), *args)), [])
            before = response()
            before["data"][0]["errors"] = [dict(path="private", message="missing YAML frontmatter")]
            out = self.cli(2, before, *args)
            self.assertNotIn(b"private", out)
            self.assertEqual(json.loads(out)[0]["after"], "absent")
            before["data"][0]["cwd"] = "different"
            self.assertEqual(self.cli(2, before, *args), b"")

    def test_error_conflicts(self):
        data = response(skill("x"))
        data["data"][0]["errors"] = [dict(path="x", message="private")]
        with self.assertRaises(ValueError):
            check.compare_errors(response(), data, True)
        self.cli(2, response(), "--compare-errors", "-")
        self.cli(2, response(), "--repeat-errors")

    def test_diagnostic_headers(self):
        doc = self.roots(1)[0]
        for data, kind in [(b"", "check-opening"), (b"---\n", "check-closing"),
                           (b"\xef\xbb\xbf---", "utf8-bom"), (b"\xff\xfe", "unicode-bom"),
                           (b"---\r\n---\r\n", "check-frontmatter"),
                           (b"---\n" + b"x" * 65537, "check-frontmatter")]:
            doc.write_bytes(data)
            self.assertEqual(check.header_issue(doc), kind)

    def test_diagnostic_uninspected(self):
        self.assertEqual(check.header_issue(Path("SKILL.md")), "uninspected")
        doc = self.roots(1)[0]
        doc.unlink()
        self.assertEqual(check.header_issue(doc), "uninspected")

    def test_diagnostic_redacted(self):
        data = response(skill("x"), skill("y"))
        data["data"][0]["errors"] = [dict(path="private", message="private detail")]
        row = check.audit(data, diagnose=True)[0]
        self.assertNotIn("private detail", json.dumps(row))
        self.assertEqual(row["discovery_errors"], [dict(kind="loader-error")])
        self.assertEqual(len(row["findings"]), 1)
        self.assertNotIn("path", row["discovery_errors"][0])

    def test_diagnostic_description(self):
        result = check.diagnostic(dict(path="x", message="missing field \x60description\x60"), True)
        self.assertEqual(result, dict(path="x", kind="check-description"))

    def test_diagnostic_cap(self):
        data = response()
        data["data"][0]["errors"] = [dict(path="x", message="x")] * 257
        with self.assertRaises(ValueError):
            check.audit(data, diagnose=True)

    def test_diagnostic_offline(self):
        self.cli(2, response(), "--diagnose")


    def fake(self, data):
        stream = b'{"id":1,"result":{}}\n{"method":"event"}\n'
        stream += json.dumps(dict(id=2, result=data)).encode() + b"\n"
        return SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(stream))

    def test_protocol(self):
        proc = self.fake(response())
        check.query(proc, "/private")
        messages = list(map(json.loads, proc.stdin.getvalue().splitlines()))
        self.assertEqual([m["method"] for m in messages], ["initialize", "initialized", "skills/list"])
        self.assertTrue(messages[-1]["params"]["forceReload"])

    def test_wrong_workspace(self):
        with self.assertRaises(ValueError):
            check.query(self.fake(response()), "/other")

    def test_short_read(self):
        proc = self.fake(response())
        proc.stdout = io.BytesIO()
        with self.assertRaises(ValueError):
            check.query(proc, "/private")

    def test_no_relative_binary(self):
        with self.assertRaises(ValueError):
            check.live("codex")


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.doc = self.root / "AGENTS.md"
        self.ref = ".agents/skills/private-demo/SKILL.md"
        self.doc.write_text(self.ref)
        self.entry = skill(str(self.root / self.ref))

    def scan(self, cwd, *entries, paths=False):
        data = response(*entries)
        data["data"][0]["cwd"] = str(cwd)
        return check.audit(data, paths=paths, agents_file=self.doc)[0]["references"]

    def test_nested(self):
        rows = self.scan(self.root / "child", self.entry)
        self.assertEqual(rows, [dict(line=1, origin="enabled", cwd="unlisted", flagged=True)])

    def test_two_enabled(self):
        child = self.root / "child"
        row, = self.scan(child, self.entry, skill(str(child / self.ref)), paths=True)
        self.assertTrue(row["flagged"])
        self.assertEqual(row["cwd"], "enabled")
        self.assertNotEqual(row["origin_path"], row["cwd_path"])

    def test_disabled(self):
        self.entry["enabled"] = False
        row, = self.scan(self.root, self.entry)
        self.assertTrue(row["flagged"])
        self.assertEqual(row["origin"], "disabled")

    def test_literal_forms(self):
        r = self.ref
        self.doc.write_bytes(f"\ufeff{r}. Read {r} here\n[doc](./{r})\n/{r} ../{r} {r}.bak".encode())
        rows = self.scan(self.root, self.entry)
        self.assertEqual([x["line"] for x in rows], [1, 1, 2])
        self.assertFalse(any(x["flagged"] for x in rows))

    def test_limits(self):
        for data in (b"", b"\xff", b"a" * 1048577, (self.ref.encode() + b"\n") * 1025):
            self.doc.write_bytes(data)
            with self.assertRaises(ValueError):
                self.scan(self.root)

    def test_live_only(self):
        from unittest.mock import patch
        with self.assertRaises(SystemExit) as ctx, patch("sys.stderr", io.StringIO()):
            check.main(["--input", "-", "--agents-file", str(self.doc)])
        self.assertEqual(ctx.exception.code, 2)



class HeaderTests(unittest.TestCase):
    def setUp(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("install PyYAML for header checks")
        self.yaml = yaml
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "SKILL.md"

    def sidecar(self, text):
        self.path.write_bytes(text.encode())
        return check.check_sidecar(self.path, self.yaml)

    def test_sidecar_valid(self):
        self.assertEqual(self.sidecar("policy: {allow_implicit_invocation: false}\n"
                                     "interface: {display_name: Sample}\n"
                                     "dependencies: {tools: [{type: mcp, value: sample}]}\n"
                                     "other: 2"), [])

    def test_sidecar_policy(self):
        for value in ['"false"', 'off', '0', '[]']:
            self.assertEqual(self.sidecar("policy:\n  allow_implicit_invocation: " + value),
                             [dict(issue="expected-boolean", field="policy.allow_implicit_invocation",
                                   line=2)])

    def test_sidecar_dependencies(self):
        rows = self.sidecar("dependencies:\n  tools:\n  - type: mcp\n  - value: ''\n")
        self.assertEqual([x["field"] for x in rows], [
            "dependencies.tools[1].value", "dependencies.tools[2].type", "dependencies.tools[2].value"])
        self.assertEqual(self.sidecar("dependencies: {tools: 1}")[0]["issue"], "expected-list")

    def test_sidecar_duplicates(self):
        rows = self.sidecar("interface:\n  display_name: private\n  display_name: []")
        self.assertEqual([x["issue"] for x in rows], ["duplicate-key", "expected-string"])
        self.assertNotIn("private", str(rows))

    def test_sidecar_limits(self):
        for data, code in [("", "expected-mapping"), ("interface: [", "invalid-yaml"),
                           ("a: &x b\nb: *x", "unsupported-alias"), (" " * 65537, "sidecar-too-large")]:
            self.assertEqual(self.sidecar(data)[0]["issue"], code)

    def issues(self, text):
        self.path.write_bytes(("---\r\n" + text.replace("\n", "\r\n") + "\r\n---").encode())
        return check.check_header(self.path, self.yaml)

    def test_types(self):
        for name, kind in [("on", "bool"), ("12", "int"), ("null", "null"),
                           ("2020-01-01", "timestamp")]:
            first, second = self.issues("name: " + name + "\ndescription: [TODO: secret]")
            self.assertEqual(first, dict(line=2, issue="expected-string", field="name", actual=kind))
            self.assertEqual(second, dict(line=3, issue="expected-string", field="description", actual="seq"))

    def test_strings(self):
        self.assertEqual(self.issues('name: "on"\ndescription: >\n  hello: world\n  ---'), [])

    def test_invalid(self):
        for text, issue in [("[secret", "invalid-yaml"), ("[]", "expected-mapping"),
                            ("name: x\nname: x", "duplicate-key"), ("{}", "missing"),
                            ('name: "  "', "blank"), ("<<: {}", "unsupported-key")]:
            self.assertEqual(self.issues(text)[0]["issue"], issue)

    def test_limits(self):
        self.path.write_bytes(b"---\nname: ok\ndescription: " + b"a" * 65536 + b"\n---")
        self.assertEqual(check.check_header(self.path, self.yaml)[0]["issue"],
                         "header-missing-or-too-long")

    def test_sidecar_fields(self):
        self.assertEqual(self.issues("name: x\ndescription: hi\ndependencies: {tools: []}\n"
                                     "interface: {}\npolicy: {}\nother: {}"), [])
        rows = check.check_header(self.path, self.yaml, codex_fields=True)
        self.assertEqual(rows, [dict(issue="review-openai-yaml", field=key, line=index)
                                for index, key in enumerate(("dependencies", "interface", "policy"), 4)])

    def test_nested_and_quoted(self):
        self.issues('name: x\ndescription: policy\nmetadata:\n  interface: {}\n"dependencies": map')
        rows = check.check_header(self.path, self.yaml, codex_fields=True)
        self.assertEqual(rows, [dict(issue="review-openai-yaml", field="dependencies", line=6)])

    def test_codex_field_cli(self):
        self.issues("name: x\ndescription: hi\ninterface: {display_name: PRIVATE}")
        args = [sys.executable, check.__file__, "--codex-fields"]
        p = subprocess.run(args + ["--input", "-"], input=b"", capture_output=True)
        self.assertEqual(p.returncode, 2)
        self.assertIn(b"requires --frontmatter", p.stderr)
        p = subprocess.run(args + ["--frontmatter", str(self.path)], capture_output=True)
        self.assertEqual(p.returncode, 1)
        self.assertIn(b"review-openai-yaml interface", p.stdout)
        self.assertNotIn(b"PRIVATE", p.stdout + p.stderr)

    def test_length(self):
        for n in (64, 65):
            self.issues('name: "  ' + "é" * n + '  "\ndescription: sample')
            rows = check.check_header(self.path, self.yaml, names={})
            expected = dict(issue="name-too-long", line=2, field="name", actual=65, limit=64)
            self.assertEqual(rows, [expected] if n == 65 else [])

    def test_duplicates(self):
        names = {}
        for i, name in enumerate(("a b", "A b", "a   b", "a\u00a0b"), 1):
            self.issues(f'name: "{name}"\ndescription: sample')
            rows = check.check_header(self.path, self.yaml, names=names, index=i)
            self.assertEqual(rows, [dict(issue="same-name", field="name", line=2,
                                         first_index=1)] if i > 2 else [])

    def test_ambiguous_keys(self):
        names = {}
        self.issues("name: a\nname: b\ndescription: sample")
        rows = check.check_header(self.path, self.yaml, names=names)
        self.assertEqual(rows, [dict(issue="duplicate-key", line=3)])
        self.assertEqual(names, {})

    def test_names_cli(self):
        self.issues("name: PRIVATE\ndescription: hi")
        args = [sys.executable, check.__file__, "--codex-names"]
        p = subprocess.run(args + ["--input", "-"], input=b"", capture_output=True)
        self.assertIn(b"requires --frontmatter", p.stderr)
        p = subprocess.run(args + ["--frontmatter", str(self.path)] * 2, capture_output=True)
        self.assertEqual(p.returncode, 1)
        self.assertIn(b"First seen in file 1", p.stdout)
        self.assertNotIn(b"PRIVATE", p.stdout + p.stderr)

    def test_private_batch(self):
        self.issues("name: x\ndescription: !secret secret")
        result = subprocess.run([sys.executable, check.__file__, "--frontmatter", str(self.path),
                                 "--frontmatter", str(self.path), "--json"], capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn(b"secret", result.stdout + result.stderr)
        self.assertEqual([r["index"] for r in json.loads(result.stdout)], [1, 2])
        self.assertNotIn(b'"path"', result.stdout)


if __name__ == "__main__":
    unittest.main()
