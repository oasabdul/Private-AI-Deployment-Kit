"""Render every example configuration into build/rendered/<name>."""

from __future__ import annotations

import shutil
from pathlib import Path

from private_ai_deployment_kit.config import load_deployment
from private_ai_deployment_kit.renderer import render_to

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "build" / "rendered"


def main() -> int:
    if OUTPUT.exists():
        shutil.rmtree(OUTPUT)
    for config_path in sorted((ROOT / "examples").glob("*.yaml")):
        deployment = load_deployment(config_path)
        destination = OUTPUT / deployment.profile.name
        bundle, _ = render_to(deployment, destination)
        print(
            f"{deployment.profile.name}: {len(bundle.files)} files, "
            f"manifest {bundle.manifest_sha256[:12]} -> {destination}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())