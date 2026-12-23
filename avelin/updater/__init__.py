"""Universal Auto Update System for AVELIN CODE (Windows Desktop)."""
from avelin.updater.manager import UpdateManager
from avelin.updater.models import (
    DownloadProgress,
    PlatformAsset,
    UpdateCheckResult,
    UpdateManifest,
    UpdateVerificationError,
)

__all__ = [
    "DownloadProgress",
    "PlatformAsset",
    "UpdateCheckResult",
    "UpdateManager",
    "UpdateManifest",
    "UpdateVerificationError",
]
