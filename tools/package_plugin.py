"""Build a deterministic Dify plugin package from a clean staging directory."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

ALWAYS_INCLUDE = {
    Path("README.md"),
    Path("LICENSE"),
    Path("icon.png"),
    Path("main.py"),
    Path("manifest.yaml"),
    Path("requirements.txt"),
    Path("provider/oasisintwrite_image_editor.yaml"),
    Path("provider/oasisintwrite_image_editor_provider.py"),
    Path("provider/__init__.py"),
    Path("tools/oasisintwrite_edit_image.py"),
    Path("tools/oasisintwrite_edit_image.yaml"),
    Path("tools/__init__.py"),
}

EXCLUDED_ROOT_NAMES = {
    ".git",
    ".github",
    ".idea",
    ".mypy_cache",
    ".pytest_cache",
    ".tmp_dify_init",
    ".venv",
    ".vscode",
    "__pycache__",
    "AGENTS.md",
    "CHANGELOG.md",
    "COMPREHENSIVE_AUDIT_REPORT.md",
    "CREATE_GITHUB_REPO.md",
    "FINAL_AUDIT_REPORT.md",
    "INSTALL_DIFY_GUIDE.md",
    "INSTALL_GUIDE.md",
    "LOCAL_INSTALL_GUIDE.md",
    "PACKAGING_SOLUTION.md",
    "PLUGIN_README.md",
    "PUSH_TO_GITHUB.md",
    "SOLVE_RELEASE_ISSUE.md",
    "START_HERE.md",
    "definitions",
    "dify-plugin-cli-v0.5.3.exe",
    "dify.exe",
    "docs",
    "env",
    "tests",
    "venv",
}

EXCLUDED_SUFFIXES = {
    ".backup",
    ".difypkg",
    ".log",
    ".pem",
    ".pyc",
}


def should_include(relative_path: Path) -> bool:
    normalized = Path(*relative_path.parts)
    if not normalized.parts:
        return False

    if normalized in ALWAYS_INCLUDE:
        return True

    if normalized.name in EXCLUDED_ROOT_NAMES:
        return False

    if any(part in EXCLUDED_ROOT_NAMES for part in normalized.parts):
        return False

    if normalized.suffix in EXCLUDED_SUFFIXES:
        return False

    if normalized.name == "__pycache__":
        return False

    return normalized in ALWAYS_INCLUDE


def build_staging_tree(staging_root: Path) -> list[Path]:
    assets_root = staging_root / "_assets"
    assets_root.mkdir(parents=True, exist_ok=True)
    copied: list[Path] = []
    for source in ROOT.rglob("*"):
        if not source.is_file():
            continue
        relative_path = source.relative_to(ROOT)
        if not should_include(relative_path):
            continue

        destination = staging_root / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        copied.append(relative_path)

    icon_source = ROOT / "icon.png"
    if icon_source.is_file():
        shutil.copy2(icon_source, assets_root / "icon.png")
    return copied


def write_zip_package(staging_root: Path, output_path: Path) -> None:
    with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for source in sorted(staging_root.rglob("*")):
            if not source.is_file():
                continue
            archive.write(source, source.relative_to(staging_root).as_posix())


def package_plugin(output_path: Path) -> subprocess.CompletedProcess[str]:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="dify-plugin-stage-") as temp_dir:
        staging_root = Path(temp_dir)
        build_staging_tree(staging_root)
        dify_executable = shutil.which("dify")
        if dify_executable is None:
            write_zip_package(staging_root, output_path)
            return subprocess.CompletedProcess(
                ["zip-fallback", str(staging_root), "-o", str(output_path)],
                0,
                stdout=f"dify CLI not found; created zip-compatible package: {output_path}\n",
                stderr="",
            )
        return subprocess.run(
            [dify_executable, "plugin", "package", str(staging_root), "-o", str(output_path)],
            cwd=ROOT,
            check=True,
            text=True,
            capture_output=True,
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        default=str(ROOT / "dist" / "oasisintwrite_image_editor.clean.difypkg"),
        help="Output difypkg path.",
    )
    args = parser.parse_args()

    result = package_plugin(Path(args.output).resolve())
    if result.stdout:
        print(result.stdout.strip())
    if result.stderr:
        print(result.stderr.strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
