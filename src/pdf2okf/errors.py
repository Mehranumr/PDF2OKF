"""Exception hierarchy. Every expected failure derives from :class:`Pdf2OkfError`."""

from __future__ import annotations


class Pdf2OkfError(Exception):
    """Base class. ``hint`` tells the user what to do next."""

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class InputError(Pdf2OkfError):
    """The input path or an option is unusable."""


class ExtractionError(Pdf2OkfError):
    """The PDF could not be opened or yielded nothing."""


class EncryptedPdfError(ExtractionError):
    """The PDF needs a password."""


class OcrError(Pdf2OkfError):
    """OCR is unavailable or failed."""


class PackageError(Pdf2OkfError):
    """An OKF package is missing, malformed or unsupported."""


class ProviderError(Pdf2OkfError):
    """An LLM provider call failed. ``retryable`` is false when repeating it is pointless."""

    def __init__(self, message: str, *, hint: str | None = None, retryable: bool = True) -> None:
        super().__init__(message, hint=hint)
        self.retryable = retryable


class MissingDependencyError(Pdf2OkfError):
    """An optional extra is not installed."""

    def __init__(self, feature: str, extra: str) -> None:
        super().__init__(
            f"{feature} needs an optional dependency that is not installed.",
            hint=f'Install it with: pip install "pdf2okf[{extra}]"',
        )
