"""Specs and tests stay in sync: every requirement has a test named after its ID, and every
ID-named test points at a requirement that exists. See specs/README.md."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEADING = re.compile(r"^### ([A-Z]+-\d{3}) .+$", re.M)
TEST_NAME = re.compile(r"^\s*def (test_([a-z]+)_(\d{3}))(?:_\w*)?\(", re.M)


def requirements():
    """{id: (file name, requirement text)} for every requirement in specs/capabilities."""
    found = {}
    for path in sorted((ROOT / "specs" / "capabilities").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        starts = [m.start() for m in HEADING.finditer(text)] + [len(text)]
        for start, end in zip(starts, starts[1:]):
            block = re.split(r"^## ", text[start:end], flags=re.M)[0]
            req_id = HEADING.match(block).group(1)
            assert req_id not in found, f"{req_id} is defined twice ({found[req_id][0]} and {path.name})"
            found[req_id] = (path.name, block)
    return found


def ids_named_in_tests():
    ids = set()
    for path in (ROOT / "tests").glob("test_*.py"):
        for m in TEST_NAME.finditer(path.read_text(encoding="utf-8")):
            ids.add(f"{m.group(2).upper()}-{m.group(3)}")
    return ids


def test_requirements_are_well_formed():
    reqs = requirements()
    assert reqs, "no requirements found under specs/capabilities"
    for req_id, (file, block) in reqs.items():
        assert "SHALL" in block, f"{req_id} ({file}) has no SHALL statement"
        assert re.search(r"^Verify: (test|manual)", block, re.M), f"{req_id} ({file}) has no 'Verify:' line"


def test_every_requirement_has_a_test():
    reqs, ids = requirements(), ids_named_in_tests()
    missing = [
        req_id for req_id, (_, block) in reqs.items()
        if req_id not in ids and not re.search(r"^Verify: manual", block, re.M)
    ]
    assert not missing, f"requirements without a test named test_<id>_...: {missing}"


def test_every_id_named_test_has_a_requirement():
    unknown = sorted(ids_named_in_tests() - set(requirements()))
    assert not unknown, f"tests refer to requirements that do not exist: {unknown}"
