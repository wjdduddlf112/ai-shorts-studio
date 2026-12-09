import json
import logging
import os
import platform
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from app.config import Settings
from app.cuda import CudaStatus, probe_cuda
from app.media import MediaError, command
from app.validation import number

LOGGER = logging.getLogger(__name__)


def optional_command(args: list[str]) -> str:
    try:
        return command(args, timeout=8).strip()
    except (MediaError, OSError, subprocess.TimeoutExpired):
        return ""


def windows_hardware() -> dict:
    cmd = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
           "$c = Get-CimInstance Win32_ComputerSystem; "
           "$p = Get-CimInstance Win32_Processor | Select-Object -First 1; "
           "$g = @(Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM); "
           "[pscustomobject]@{cpu=$p.Name; ram=$c.TotalPhysicalMemory; gpus=$g} | ConvertTo-Json -Compress")
    result = optional_command(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd])
    try:
        return json.loads(result.lstrip("\ufeff"))
    except ValueError:
        return {}


def available_threads() -> int:
    affinity = getattr(os, "sched_getaffinity", None)
    return max(1, len(affinity(0)) if affinity else (os.cpu_count() or 1))


def cpu_and_ram() -> tuple[str, int, list]:
    cpu = platform.processor() or platform.machine()
    if os.name == "nt":
        data = windows_hardware()
        gpu_entries = [{"name": item["Name"], "vram_mib": None} for item in (data.get("gpus") or [])]
        return data.get("cpu") or cpu, int(data.get("ram") or 0), gpu_entries
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        cpu = next((line.split(":", 1)[1].strip() for line in cpuinfo.read_text().splitlines()
                    if line.startswith("model name") and ":" in line), cpu)
    ram = 0
    if hasattr(os, "sysconf"):
        try:
            ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        except (ValueError, OSError):
            pass
    gpu_entries = []
    pci = optional_command(["lspci"])
    for line in pci.splitlines():
        kinds = ("VGA compatible controller:", "3D controller:", "Display controller:")
        gpu_entries += [{"name": line.split(kind, 1)[1].strip(), "vram_mib": None}
                        for kind in kinds if kind in line]
    return cpu, ram, gpu_entries


@dataclass(frozen=True)
class Hardware:
    os: str
    cpu: str
    logical_cpus: int
    ram_gib: float
    gpus: list[dict]
    vram_mib: int
    disk_free_gib: float
    python: str
    ffmpeg: str | None
    ffprobe: str | None
    libass: bool
    libx264: bool
    cuda_visible: bool
    cuda: CudaStatus
    ollama: str | None
    ollama_running: bool
    ollama_models: list[str]

    def data(self) -> dict:
        return asdict(self)


def inspect(workspace: Path, ollama_url: str) -> Hardware:
    from app.local_llm import Ollama

    cpu, ram, gpus = cpu_and_ram()
    result = optional_command(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    nvidia = [{"name": line.rsplit(",", 1)[0].strip(), "vram_mib": int(number(line.rsplit(",", 1)[1]))}
              for line in result.splitlines() if "," in line]
    if nvidia:
        gpus = nvidia + [item for item in gpus if "nvidia" not in item["name"].lower()]
    cuda = probe_cuda()
    installed = Ollama(ollama_url).installed()
    filters = optional_command(["ffmpeg", "-hide_banner", "-filters"])
    encoders = optional_command(["ffmpeg", "-hide_banner", "-encoders"])
    ffmpeg = optional_command(["ffmpeg", "-version"]).splitlines()
    ffprobe = optional_command(["ffprobe", "-version"]).splitlines()
    return Hardware(
        os=platform.platform(), cpu=cpu, logical_cpus=available_threads(), ram_gib=round(ram / 2**30, 2),
        # CUDA and nvidia-smi can enumerate multiple cards in different orders.
        gpus=gpus, vram_mib=min((gpu["vram_mib"] for gpu in nvidia), default=0),
        disk_free_gib=round(shutil.disk_usage(workspace).free / 2**30, 2),
        python=platform.python_version(), ffmpeg=ffmpeg[0] if ffmpeg else None,
        ffprobe=ffprobe[0] if ffprobe else None, libass=" ass " in filters, libx264=" libx264 " in encoders,
        cuda_visible=cuda.devices > 0, cuda=cuda,
        ollama=shutil.which("ollama"), ollama_running=installed is not None,
        ollama_models=installed or [],
    )


def whisper_profile(settings: Settings, hardware: Hardware) -> tuple[str, str, str]:
    conf = settings.whisper
    compute = hardware.cuda.compute_type if conf.device != "cpu" else None
    if conf.device == "cuda" and not compute:
        LOGGER.warning("CUDA unavailable. Using CPU int8: %s", hardware.cuda.detail)
    model = conf.model
    if model == "auto":
        if compute:
            if compute in ("int8_float16", "float16") and hardware.vram_mib >= 6000 and hardware.ram_gib >= 8:
                model = "large-v3-turbo"
            else:
                model = "medium" if hardware.vram_mib >= 8000 else "small"
        elif hardware.ram_gib >= 8 and hardware.logical_cpus >= 3:
            model = "large-v3-turbo"
        else:
            model = "small" if hardware.ram_gib >= 8 else "base"
    return (model, "cuda", compute) if compute else (model, "cpu", "int8")


def ollama_profile(settings: Settings, hardware: Hardware) -> str:
    """Prefer an installed local model appropriate to the machine's memory.
    
    Explicit model choices remain untouched; auto never downloads a model.
    Retain legacy defaults when no supported model is installed.
    """
    requested = settings.highlights.ollama_model
    if requested != "auto":
        return requested
    small, medium, large = "qwen2.5:1.5b", "qwen2.5:3b", "qwen2.5:7b"
    available = set(hardware.ollama_models)
    if hardware.vram_mib >= 8000 and hardware.ram_gib >= 8:
        order = (large, medium, small)
    elif hardware.ram_gib >= 8 and (hardware.vram_mib >= 4000 or hardware.ram_gib >= 16):
        order = (medium, small, large)
    else:
        order = (small, medium, large)
    return next((name for name in order if name in available),
                large if order[0] == large else small)
