"""Export the existing Compose configuration to a private Kubernetes Secret file.

Run with Python 3 inside WSL while folio-api-1 is still running. No dependencies.
Credentials never appear on stdout or in command-line arguments.
"""

import argparse
import base64
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit, urlunsplit


def docker_output(*arguments):
    result = subprocess.run(
        ["docker", *arguments], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False,
    )
    if result.returncode:
        raise RuntimeError("Docker inspection failed; check the container name and that it is running")
    return result.stdout.decode("utf-8").strip()


def host_url(value):
    """Replace only known Compose aliases; preserve encoded credentials verbatim."""
    parsed = urlsplit(value)
    if parsed.hostname not in {"pgvector", "redis", "minio"}:
        return value
    credentials, separator, _ = parsed.netloc.rpartition("@")
    authority = credentials + separator if separator else ""
    authority += "127.0.0.1"
    if parsed.port is not None:
        authority += ":" + str(parsed.port)
    return urlunsplit(parsed._replace(netloc=authority))


def render_secret(values):
    header = (
        "apiVersion: v1\nkind: Secret\nmetadata:\n"
        "  name: folio-secrets\n  namespace: default\n"
        "  labels:\n    app.kubernetes.io/part-of: folio\n"
        "type: Opaque\nstringData:\n"
    )
    return header + "".join(
        "  " + key + ": " + json.dumps(value, ensure_ascii=True) + "\n"
        for key, value in sorted(values.items())
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--container", default="folio-api-1")
    parser.add_argument("--output", type=Path, default=Path(".data/kubernetes/folio-secret.yaml"))
    args = parser.parse_args()
    if args.output.exists():
        raise RuntimeError("Output already exists; use --output with a new filename")
    inspected = json.loads(docker_output("inspect", args.container))
    values = {}
    for entry in inspected[0]["Config"]["Env"]:
        key, separator, value = entry.partition("=")
        if separator and re.fullmatch(r"DOCAGENT_[A-Z0-9_]+", key):
            values[key] = value
    for name in ("DOCAGENT_DATABASE_URL", "DOCAGENT_REDIS_URL", "DOCAGENT_S3_ENDPOINT_URL"):
        if values.get(name):
            values[name] = host_url(values[name])
    if not values.get("DOCAGENT_DATABASE_URL", "").startswith("postgresql"):
        raise RuntimeError("This profile requires the existing PostgreSQL database URL")
    if not values.get("DOCAGENT_REDIS_URL", "").startswith(("redis://", "rediss://")):
        raise RuntimeError("Missing Redis connection URL")
    if not values.get("DOCAGENT_S3_BUCKET"):
        raise RuntimeError("This profile requires the existing S3/MinIO bucket configuration")
    if not values.get("DOCAGENT_ENCRYPTION_KEY"):
        values["DOCAGENT_ENCRYPTION_KEY"] = docker_output(
            "exec", args.container, "python", "-c",
            "from docagent.config import settings; "
            "print((settings().data_dir / '.encryption-key').read_text().strip())",
        )
    key_bytes = base64.b64decode(
        values["DOCAGENT_ENCRYPTION_KEY"], altchars=b"-_", validate=True,
    )
    if len(key_bytes) != 32:
        raise RuntimeError("The existing encryption key is invalid; do not generate a replacement")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as target:
        target.write(render_secret(values))
    print("Created " + str(args.output) + "; credentials were not printed. Keep this file private.")


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        raise SystemExit("Secret preparation failed; check Docker access and the source configuration") from None
