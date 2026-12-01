"""Regression tests for the opt-in bundle hardening pass.

The pass is deliberately reversible and staged-only. These tests pin the safety rules that
matter if the minifier is later swapped out: only shorter output replaces a source, classic
browser scripts stay classic, CSS is treated separately, and a disabled pass says so.
"""
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "package.py"


@pytest.fixture
def package_module():
    spec = importlib.util.spec_from_file_location("luminfest_package_hardening", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _writer(mapping, calls):
    def fake(source, destination):
        calls.append(source.name)
        destination.write_bytes(mapping.get(source.name, source.read_bytes()))
        return "fake-minifier 1.0"
    return fake


def test_harden_web_assets_replaces_only_shorter_targets(package_module, tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    (web / "app.js").write_text("/* a long comment */\nlet value = 1;\n")
    (web / "styles.css").write_text("/* spacing */\nbody { color: red; }\n")
    (web / "README.md").write_text("do not touch me\n")
    verified = []
    minifier = _writer({"app.js": b"let value=1;", "styles.css": b"body{color:red}"}, [])
    record = package_module.harden_web_assets(
        web, minifier=minifier, verifier=lambda path: verified.append(path.name))

    assert record["applied"] is True
    assert record["tool"].startswith("fake-minifier 1.0")
    assert [item["path"] for item in record["files"]] == ["app.js", "styles.css"]
    assert (web / "app.js").read_bytes() == b"let value=1;"
    assert (web / "styles.css").read_bytes() == b"body{color:red}"
    assert (web / "README.md").read_text() == "do not touch me\n"
    assert len(verified) == 1 and verified[0].endswith(".js")


def test_harden_web_assets_refuses_to_turn_a_classic_script_into_a_module(package_module, tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    source = web / "cards.js"
    source.write_text("(function(){ window.LuminfestCards = {}; })();\n")
    minifier = _writer({"cards.js": b"export default {};"}, [])

    with pytest.raises(RuntimeError, match="classic script into a module"):
        package_module.harden_web_assets(
            web, minifier=minifier, verifier=lambda path: None)
    assert source.read_text().startswith("(function()")


def test_harden_web_assets_leaves_a_file_alone_if_minification_is_not_shorter(package_module, tmp_path):
    web = tmp_path / "web"
    web.mkdir()
    source = web / "tiny.js"
    source.write_bytes(b"a();")
    record = package_module.harden_web_assets(
        web, minifier=_writer({"tiny.js": b"a(); /* longer */"}, []),
        verifier=lambda path: None)

    assert record["applied"] is False
    assert record["files"] == []
    assert source.read_bytes() == b"a();"


def test_disabled_hardening_is_recorded_as_disabled(package_module, tmp_path):
    record = package_module.harden_staged_bundle(tmp_path, enabled=False)
    assert record["applied"] is False
    assert record["native"] == {"applied": False}
    assert record["web"] == {"applied": False}
    assert "--harden" in record["reason"]
