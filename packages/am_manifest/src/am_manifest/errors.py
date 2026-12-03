"""`ManifestError` (docs/plan/07 §1.2)."""

from typing import Any

MAX_ERRORS = 50


class ManifestError(Exception):
    """Raised with every problem found: `errors = [{"path", "code", "message"}]`.

    `path` is a JSON pointer into the manifest ("" = the whole document) or, for bundle build
    rules, the file inside the bundle (e.g. "pyproject.toml"). Errors are sorted by path and
    capped at 50.
    """

    def __init__(self, errors: list[dict[str, Any]]):
        ordered = sorted(errors, key=lambda e: (e["path"], e["code"], e["message"]))
        self.errors: list[dict[str, Any]] = ordered[:MAX_ERRORS]
        first = self.errors[0] if self.errors else {"path": "", "code": "", "message": ""}
        super().__init__(
            f"{len(errors)} manifest error(s); first: {first['path']}: "
            f"{first['code']}: {first['message']}"
        )


def error(path: str, code: str, message: str) -> dict[str, Any]:
    return {"path": path, "code": code, "message": message}
