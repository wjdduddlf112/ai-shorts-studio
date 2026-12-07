"""Isolated CUDA startup check for the pinned CTranslate2 wheel."""

import ctypes
import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from app.media import MediaError, command

COMPUTE_TYPES = ("int8_float16", "int8_float32", "int8", "float16", "float32")


@dataclass(frozen=True)
class CudaStatus:
    devices: int
    compute_type: str | None
    detail: str


def check_cublas() -> None:
    if os.name == "nt":
        name = "cublas64_12.dll"
        cuda_path = os.environ.get("CUDA_PATH")
        candidate = Path(cuda_path) / "bin" / name if cuda_path else None
        # CTranslate2 searches CUDA_PATH\bin, then the Windows DLL search path.
        if candidate and candidate.is_file():
            library = ctypes.CDLL(str(candidate))
        else:
            library = ctypes.CDLL(name, winmode=0)
    else:
        library = ctypes.CDLL("libcublas.so.12")

    create = library.cublasCreate_v2
    create.argtypes = (ctypes.POINTER(ctypes.c_void_p),)
    create.restype = ctypes.c_int
    destroy = library.cublasDestroy_v2
    destroy.argtypes = (ctypes.c_void_p,)
    destroy.restype = ctypes.c_int
    handle = ctypes.c_void_p()
    status = create(ctypes.byref(handle))
    if status != 0:
        raise RuntimeError(f"cuBLAS context initialization failed (status {status})")
    destroy(handle)


def check_runtime() -> CudaStatus:
    devices = 0
    try:
        import ctranslate2

        devices = ctranslate2.get_cuda_device_count()
        if devices == 0:
            return CudaStatus(0, None, "No CUDA device visible to CTranslate2")
        supported = ctranslate2.get_supported_compute_types("cuda", device_index=0)
        compute = next((name for name in COMPUTE_TYPES if name in supported), None)
        if compute is None:
            return CudaStatus(devices, None, "No supported Whisper compute type on CUDA device 0")
        check_cublas()
    except (AttributeError, ImportError, OSError, RuntimeError, ValueError) as exc:
        return CudaStatus(devices, None, f"{type(exc).__name__}: {exc}")
    return CudaStatus(devices, compute, "CUDA device 0 and CUDA 12 cuBLAS context initialized")


def probe_cuda() -> CudaStatus:
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe":
        executable = executable.with_name("python.exe")
    try:
        output = command([str(executable), "-X", "utf8", "-m", "app.cuda"], timeout=15)
        return CudaStatus(**json.loads(output))
    except (MediaError, OSError, subprocess.TimeoutExpired, TypeError, ValueError) as exc:
        return CudaStatus(0, None, f"CUDA probe failed: {exc}")


if __name__ == "__main__":
    print(json.dumps(asdict(check_runtime())))
