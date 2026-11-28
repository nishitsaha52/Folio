import io
import runpy
import tarfile
from pathlib import Path


def test_build_context_includes_current_sources_and_excludes_local_secrets(monkeypatch):
    root = Path(__file__).resolve().parent.parent
    builder = runpy.run_path(str(root / "scripts" / "build-image.py"))
    original_add = tarfile.TarFile.add
    visited = []

    def record_add(archive, name, *args, **kwargs):
        visited.append(Path(name).relative_to(root))
        return original_add(archive, name, *args, **kwargs)

    monkeypatch.setattr(tarfile.TarFile, "add", record_add)
    context = io.BytesIO()
    builder["build_context"](root, context)
    with tarfile.open(fileobj=context) as archive:
        names = set(archive.getnames())
        assert "frontend/src/paths.ts" in names
        assert "frontend/src/vite-env.d.ts" in names
        assert "Dockerfile" in names
        assert "backend/docagent/config.py" in names
        assert not any(name.startswith((".env", ".data/", ".git/", ".pytest_cache/"))
                       for name in names)
        assert not any("node_modules" in name or "__pycache__" in name for name in names)
    assert Path(".pytest_cache") not in visited


def test_failed_docker_build_does_not_run_image_verification(monkeypatch):
    import subprocess
    import sys

    root = Path(__file__).resolve().parent.parent
    builder = runpy.run_path(str(root / "scripts" / "build-image.py"))
    calls = []

    def failed_build(command, **kwargs):
        calls.append(command)
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(subprocess, "run", failed_build)
    monkeypatch.setattr(sys, "argv", ["build-image.py", "--base-path", "/folio"])
    import pytest

    with pytest.raises(subprocess.CalledProcessError):
        builder["main"]()
    assert len(calls) == 1
    assert calls[0][:2] == ["docker", "build"]
