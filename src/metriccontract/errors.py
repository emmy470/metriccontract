"""User-facing errors.

The CLI turns these into readable messages and exit code 2.  Internal
exceptions are deliberately not swallowed so that programming errors remain
debuggable during development.
"""

from __future__ import annotations


class MetricContractError(Exception):
    """Base class for expected, user-facing errors."""


class ConfigError(MetricContractError):
    """The contract file is missing, malformed, or semantically invalid."""


class StaleCheckError(ConfigError):
    """A desktop check no longer matches the files or scope being reviewed."""


class ScanError(MetricContractError):
    """SQL paths cannot be scanned or contain no usable statements."""


class ChangeError(MetricContractError):
    """Git changed-file discovery failed or is not available."""


class DiffError(MetricContractError):
    """Fingerprint documents cannot be loaded or compared."""
