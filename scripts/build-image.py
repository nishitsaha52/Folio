"""Build from an explicit source archive, avoiding WSL cache-directory metadata.

Usage: python3 scripts/build-image.py --base-path /folio --tag docagent:local
Only Python's standard library and the Docker CLI are required.
"""

import argparse
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

SOURCE_PATHS = (
    "Dockerfile", "pyproject.toml", "uv.lock", "backend", "examples",
    "frontend/package.json", "frontend/package-lock.json", "frontend/index.html",
    "frontend/tsconfig.json", "frontend/vite.config.ts", "frontend/vitest.config.ts",
    "frontend/src", "frontend/public",
)
EXCLUDED_NAMES = {".git", ".venv", ".data", "node_modules", "dist", "__pycache__",
                  ".pytest_cache", ".ruff_cache"}
VERIFY_FRONTEND = """
from pathlib import Path
import sys
html = Path('/app/frontend/dist/index.html').read_text()
base = sys.argv[1] + '/'
assert 'src="' + base + 'assets/' in html, 'Unexpected JavaScript base path'
assert 'href="' + base + 'assets/' in html, 'Unexpected CSS base path'
assert 'href="' + base + 'favicon.svg"' in html, 'Unexpected favicon base path'
print('Verified image frontend paths: ' + base)
"""


def source_filter(info):
    parts = PurePosixPath(info.name).parts
    if any(part in EXCLUDED_NAMES or part.startswith(".env") for part in parts):
        return None
    if info.name.endswith((".pyc", ".pyo")):
        return None
    return info


def build_context(root, target):
    # tarfile reads source data without copying Windows extended attributes.
    # The root directory and its unreadable caches are never traversed.
    with tarfile.open(fileobj=target, mode="w") as archive:
        for relative in SOURCE_PATHS:
            archive.add(root / relative, arcname=relative, filter=source_filter)
    target.seek(0)


def base_path(value):
    value = value.strip().rstrip("/")
    if value and (not re.fullmatch(r"(?:/[A-Za-z0-9._~-]+)+", value)
                  or any(part in {".", ".."} for part in value.split("/"))):
        raise argparse.ArgumentTypeError("Use an absolute path prefix such as /folio")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", default="docagent:local")
    parser.add_argument("--base-path", type=base_path, default="")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent.parent
    with tempfile.TemporaryDirectory(prefix="folio-build-") as context_dir:
        with tempfile.TemporaryFile() as context:
            build_context(root, context)

            # Extract the filtered source archive onto the Linux filesystem.
            # Avoid Docker stdin archive-detection differences across runners.
            with tarfile.open(fileobj=context, mode="r:*") as archive:
                archive.extractall(path=context_dir, filter="data")

        dockerfile = Path(context_dir) / "Dockerfile"

        subprocess.run(
            [
                "docker", "build",
                "--file", str(dockerfile),
                "--build-arg", "DOCAGENT_BASE_PATH=" + args.base_path,
                "--tag", args.tag,
                context_dir,
            ],
            check=True,
        )
    # Do not import an old image after a failed build or a mismatched base path.
    subprocess.run(
        ["docker", "run", "--rm", "--network", "none", "--entrypoint", "python",
         args.tag, "-c", VERIFY_FRONTEND, args.base_path], check=True,
    )


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(exc.returncode) from None
