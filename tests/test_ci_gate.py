"""The CI gate's own checks (scripts/ci/gate.py) and the Windows skip list (tests/conftest.py)."""

from __future__ import annotations

import ast
import importlib.util
import random
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parent.parent
GATE_PATH = ROOT / "scripts" / "ci" / "gate.py"

pytestmark = pytest.mark.skipif(sys.version_info < (3, 11), reason="gate.py needs tomllib")


@pytest.fixture(scope="module")
def gate():
    spec = importlib.util.spec_from_file_location("ci_gate", GATE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GOOD = """\
name: x
on:
  pull_request:
permissions:
  contents: read
jobs:
  a:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1  # v7.0.1
      - run: echo ok
"""


def problems_of(gate, tmp_path, text):
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True, exist_ok=True)
    path = wf / "w.yml"
    path.write_text(text)
    gate.ROOT = tmp_path
    try:
        return gate.workflow_problems(path)
    finally:
        gate.ROOT = ROOT


def test_a_clean_workflow_passes(gate, tmp_path):
    assert problems_of(gate, tmp_path, GOOD) == []


@pytest.mark.parametrize(
    "change, expected",
    [
        (("  pull_request:", "  pull_request_target:"), "pull_request_target"),
        (("@3d3c42e5aac5ba805825da76410c181273ba90b1", "@v7"), "not pinned by full commit SHA"),
        (("    timeout-minutes: 5\n", ""), "has no timeout-minutes"),
        (("  contents: read", "  contents: write"), "top-level permissions must be read-only"),
        (("permissions:\n  contents: read\n", ""), "no top-level permissions"),
        (("    timeout-minutes: 5\n", "    timeout-minutes: 5\n    continue-on-error: true\n"), "continue-on-error"),
    ],
)
def test_each_policy_rule_is_enforced(gate, tmp_path, change, expected):
    problems = problems_of(gate, tmp_path, GOOD.replace(*change))
    assert any(expected in p for p in problems), problems


def test_local_actions_need_no_pin(gate, tmp_path):
    assert (
        problems_of(
            gate,
            tmp_path,
            GOOD.replace("actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1", "./.github/actions/local"),
        )
        == []
    )


def test_the_repo_workflows_pass_the_policy(gate):
    assert gate.workflows() == []


def test_every_python_dependency_is_pinned_exactly(gate, tmp_path):
    out = tmp_path / "pins.txt"
    assert gate.pins(out) == []
    lines = out.read_text().splitlines()
    assert lines and all("==" in line and ";" not in line for line in lines)


def test_leak_patterns(gate):
    home = "/" + "Users/" + "someone/project"
    assert gate.MACHINE_PATH.search(home)
    assert gate.MACHINE_PATH.search("/" + "home/" + "someone")
    assert not gate.MACHINE_PATH.search("/" + "Users/" + "Shared/x")
    mail = "someone" + "@" + "mail.test"
    assert gate.EMAIL.search(mail) and not gate.EMAIL_OK.search(mail)
    for ok in ("a" + "@" + "example.com", "1+a" + "@" + "users.noreply.github.com"):
        assert gate.EMAIL_OK.search(gate.EMAIL.search(ok).group(0))
    assert not gate.EMAIL.search("cargo-deny" + "@" + "0.22.1")  # a version, not an address


def test_conflict_markers_are_found(gate, tmp_path):
    ours, base, mid, theirs = "<" * 7, "|" * 7, "=" * 7, ">" * 7
    text = f"intro\n{ours} HEAD\nmine\n{base} base\nold\n{mid}\nyours\n{theirs} origin/main\nend\n"
    found = gate.conflict_problems(text, "docs/safety.md")
    assert [p.split(": ", 1)[0] for p in found] == ["docs/safety.md:2", "docs/safety.md:4", "docs/safety.md:8"]
    # A bare marker line with nothing after it counts too.
    assert gate.conflict_problems(f"{ours}\nx\n{theirs}\n", "a.py") != []
    # Markdown headings, diff hunks in prose and arrows are not markers.
    clean = f"Title\n{mid}\n\n    {ours} indented in a code block\nx <<<<<<<< y\n{'>' * 8} eight\n-> and >> stay\n"
    assert gate.conflict_problems(clean, "README.md") == []


def test_the_repo_has_no_conflict_markers(gate):
    assert gate.conflicts() == []


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "ci" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_release_fills_the_cask_version_and_sha256():
    fill = load_script("fill_cask").fill
    cask = 'cask "freefall" do\n  version "0.0.0"\n  sha256 "' + "0" * 64 + '"\nend\n'
    out = fill(cask, "1.2.3", "ab" * 32)
    assert '  version "1.2.3"' in out and '  sha256 "' + "ab" * 32 + '"' in out
    for bad in (("v1.2.3", "ab" * 32), ("1.2.3", "xyz"), ("1.2.3", "AB" * 32)):
        with pytest.raises(SystemExit):
            fill(cask, *bad)
    with pytest.raises(SystemExit):
        fill(cask.replace('  version "0.0.0"\n', ""), "1.2.3", "ab" * 32)


def test_the_real_cask_can_be_filled():
    cask = ROOT / "packaging" / "homebrew" / "freefall.rb"
    if not cask.is_file():
        pytest.skip("no cask in this tree (the public export has none)")
    out = load_script("fill_cask").fill(cask.read_text(), "1.2.3", "cd" * 32)
    assert 'version "1.2.3"' in out and "0" * 64 not in out


def test_windows_skip_list_names_only_tests_that_exist():
    """A stale entry would silently skip nothing; a typo would never skip. Both fail here."""
    conftest = ROOT / "tests" / "conftest.py"
    spec = importlib.util.spec_from_file_location("tests_conftest", conftest)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    missing = []
    for node_id, reason in mod.WINDOWS_KNOWN_FAILURES.items():
        assert reason.strip(), node_id
        rel, name = node_id.split("::")
        tree = ast.parse((ROOT / rel).read_text())
        names = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        if name not in names:
            missing.append(node_id)
    assert missing == []


@pytest.mark.parametrize("key", ["  a:  # the only job\n", "  a :\n"])
def test_a_job_key_written_plainly_still_needs_a_timeout(gate, tmp_path, key):
    """YAML lets a job key carry a comment or a space before the colon. The gate
    must still see the job, or a missing timeout hides behind that spelling."""
    text = GOOD.replace("  a:\n", key).replace("    timeout-minutes: 5\n", "")
    problems = problems_of(gate, tmp_path, text)
    assert any("job a has no timeout-minutes" in p for p in problems), problems


def _email(local, domain):
    return local + "@" + domain


def _email_results(matches):
    return [(match.span(), match.group()) for match in matches]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "plain words",
        "a" * 1000,
        _email("user", "example.org"),
        _email("name+tag", "example.org"),
        _email("first", "host.invalid") + " " + _email("second", "example.org"),
        _email("a", "users.noreply.github.com") + "+" + _email("private", "host.invalid"),
        _email("a", "b.comtwo") + "@other.org",
        _email("a", "b.com") + "+" + _email("two", "other.org"),
        _email("a", "b.com") + "-" + _email("two", "other.org"),
        _email("a", "b.com") + "/" + _email("two", "other.org"),
        _email("a", "b.com") + "@other.org",
        _email("a", "invalid") + "@valid.org",
        _email("a", "domain.123") + " " + _email("example", "valid.org"),
        _email("a..b", "a-b.example"),
        _email(".+--", "a-b.example"),
        _email("x", "\u00e9.example"),
        _email("\u00e9", "host.example"),
        _email("\u4e2d\u6587", "host.example"),
        _email("x", "y.c\u4e2d\u6587"),
        _email("one", "host.invalid") + "\n" + _email("two", "example.org"),
    ],
)
def test_email_scan_preserves_original_match_spans_and_values(gate, text):
    assert _email_results(gate.email_matches(text)) == _email_results(gate.EMAIL.finditer(text))


def test_email_scan_seeded_differential_matches(gate):
    rng = random.Random(837974)
    alphabet = "abcABC019._+-@/ :;,\n\u00e9\u4e2d"
    fragments = [
        _email("a", "b.com"),
        _email("first", "example.org"),
        _email("x", "users.noreply.github.com"),
        "@invalid",
        _email("a", "b.com") + "+" + _email("private", "host.invalid"),
    ]
    for _ in range(4000):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randrange(1, 120)))
        if rng.randrange(2):
            position = rng.randrange(len(text) + 1)
            text = text[:position] + rng.choice(fragments) + text[position:]
        assert _email_results(gate.email_matches(text)) == _email_results(gate.EMAIL.finditer(text)), repr(text)


def test_leaks_does_not_search_no_at_word_suffixes(gate, tmp_path, monkeypatch):
    path = tmp_path / "fixture.txt"
    path.write_text("a" * 100000, encoding="utf-8")
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "tracked_text_files", lambda skip=(): [path])
    matcher = Mock()
    matcher.finditer.side_effect = AssertionError("must not search every word suffix")
    monkeypatch.setattr(gate, "EMAIL", matcher)
    assert gate.leaks() == []
    matcher.finditer.assert_not_called()
    matcher.match.assert_not_called()


def test_invalid_email_domain_checks_one_candidate(gate, monkeypatch):
    matcher = Mock(wraps=gate.EMAIL)
    monkeypatch.setattr(gate, "EMAIL", matcher)
    assert list(gate.email_matches("a" * 100000 + "@invalid")) == []
    assert matcher.match.call_count == 1


def test_leaks_keeps_email_classification_and_machine_paths(gate, tmp_path, monkeypatch):
    path = tmp_path / "fixture.txt"
    personal = _email("person", "private.invalid")
    machine = "/home/" + "person/project"
    path.write_text(
        "a" * 30000 + "\n" + machine + "\n" + _email("user", "example.org") + "\n" + personal + "\n", encoding="utf-8"
    )
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "tracked_text_files", lambda skip=(): [path])
    findings = gate.leaks()
    assert len(findings) == 2
    assert "fixture.txt:2: machine path" in findings[0]
    assert "fixture.txt:4: email" in findings[1]


def test_leaks_keeps_adjacent_private_address_after_allowed_noreply(gate, tmp_path, monkeypatch):
    path = tmp_path / "fixture.txt"
    private = _email("private", "host.invalid")
    path.write_text(_email("a", "users.noreply.github.com") + "+" + private, encoding="utf-8")
    monkeypatch.setattr(gate, "ROOT", tmp_path)
    monkeypatch.setattr(gate, "tracked_text_files", lambda skip=(): [path])
    findings = gate.leaks()
    assert len(findings) == 1
    assert "+" + private in findings[0]
