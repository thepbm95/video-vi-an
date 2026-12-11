class VianError(Exception):
    """Base class for application errors."""


class UnsafePathError(VianError):
    """Raised when a path would escape the configured data root."""


class ImmutableFieldError(VianError):
    """Raised when code tries to change a write-once field (e.g. source hash/path)."""


class MusicRightsError(VianError):
    """Raised when a music asset would become active without rights evidence."""


class SecretSettingError(VianError):
    """Raised when a secret-looking key is written to the settings table."""


class NotFoundError(VianError):
    """Raised when a repository lookup by ID finds no row."""


class InvalidMediaError(VianError):
    """Raised when a media file cannot be probed or decoded (corrupt or not a video)."""


class IntelligenceDependencyError(VianError):
    """Raised when a local ML adapter is selected but its optional package is not installed."""


class BrandSnapshotStateError(VianError, ValueError):
    """A snapshot is not in a state that allows the requested operation."""


class MenuImportError(VianError, ValueError):
    """An owner-supplied menu file is unreadable, malformed or inconsistent."""


class MenuImportRefused(MenuImportError):
    """The menu file is well-formed but the owner has not approved it (yet)."""
