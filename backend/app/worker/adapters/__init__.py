from app.worker.adapters.base import CaptureAdapter
from app.worker.adapters.linux import LinuxCaptureAdapter
from app.worker.adapters.windows import WindowsCaptureAdapter


def get_capture_adapter(os_type: str) -> CaptureAdapter:
    if os_type.strip().lower() == "windows":
        return WindowsCaptureAdapter()
    return LinuxCaptureAdapter()


__all__ = ["CaptureAdapter", "LinuxCaptureAdapter", "WindowsCaptureAdapter", "get_capture_adapter"]

