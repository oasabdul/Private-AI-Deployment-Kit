"""GPU tests on a real NVIDIA host. Not part of basic contribution."""

from __future__ import annotations

import shutil
import subprocess

import pytest


@pytest.mark.gpu
def test_nvidia_smi_reports_a_gpu() -> None:
    if shutil.which("nvidia-smi") is None:
        pytest.skip("nvidia-smi is not installed")
    result = subprocess.run(
        ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip(), "nvidia-smi returned no GPUs"