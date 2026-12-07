from dataclasses import dataclass


@dataclass(frozen=True)
class GateVerdict:
    passed: bool
    files_changed: int = 0
    lines_changed: int = 0
    spec_slug: str = ""
    reason: str = ""
