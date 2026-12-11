import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import psutil


@dataclass(frozen=True)
class HardwareProfile:
    cpu_count: int
    ram_total_bytes: int
    disk_free_bytes: int
    gpu_name: str | None = None
    vram_mb: int | None = None


class HardwareProbe:
    @staticmethod
    def detect(path: Path | None = None) -> HardwareProfile:
        """Probe CPU/RAM/free disk at `path`; NVIDIA GPU info is optional (nvidia-smi)."""
        target = (path or Path.cwd()).resolve()
        while not target.exists() and target != target.parent:
            target = target.parent
        gpu_name, vram_mb = _detect_nvidia_gpu()
        return HardwareProfile(
            cpu_count=os.cpu_count() or 1,
            ram_total_bytes=int(psutil.virtual_memory().total),
            disk_free_bytes=shutil.disk_usage(target).free,
            gpu_name=gpu_name,
            vram_mb=vram_mb,
        )


def _detect_nvidia_gpu() -> tuple[str | None, int | None]:
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return None, None
    try:
        result = subprocess.run(  # noqa: S603
            [exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        name, vram = (part.strip() for part in result.stdout.splitlines()[0].split(","))
        return name, int(vram)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None, None
