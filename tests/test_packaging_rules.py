"""Packaging whitelist tests."""

from __future__ import annotations

import zipfile
from pathlib import Path

from tools import package_plugin
from tools.package_plugin import ALWAYS_INCLUDE, should_include


def test_packaging_whitelist_contains_editor_files():
    assert Path("LICENSE") in ALWAYS_INCLUDE
    assert Path("provider/oasisintwrite_image_editor.yaml") in ALWAYS_INCLUDE
    assert Path("provider/oasisintwrite_image_editor_provider.py") in ALWAYS_INCLUDE
    assert Path("tools/oasisintwrite_edit_image.yaml") in ALWAYS_INCLUDE
    assert Path("tools/oasisintwrite_edit_image.py") in ALWAYS_INCLUDE


def test_packaging_excludes_tests_and_artifacts():
    assert not should_include(Path("tests/test_oasisintwrite_edit_image_tool.py"))
    assert not should_include(Path("dist/oasisintwrite_image_editor.clean.difypkg"))
    assert not should_include(Path("secret.pem"))


def test_package_plugin_falls_back_to_zip_when_dify_cli_is_missing(tmp_path, monkeypatch):
    def fake_build_staging_tree(staging_root):
        (staging_root / "manifest.yaml").write_bytes(b'version: "0.0.7"\n')
        return [Path("manifest.yaml")]

    monkeypatch.setattr(package_plugin, "build_staging_tree", fake_build_staging_tree)
    monkeypatch.setattr(package_plugin.shutil, "which", lambda executable: None)

    output_path = tmp_path / "plugin.difypkg"
    result = package_plugin.package_plugin(output_path)

    assert result.returncode == 0
    assert "zip-compatible package" in result.stdout
    with zipfile.ZipFile(output_path) as archive:
        assert archive.read("manifest.yaml").decode("utf-8") == 'version: "0.0.7"\n'
