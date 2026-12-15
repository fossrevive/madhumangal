"""Pure stdlib guardrailed filesystem package (create-only writes, archive-only moves, zero delete)."""

from .ops import safe_archive, safe_list, safe_policy_status, safe_read, safe_stat, safe_write_new
from .policy import (
    DEFAULT_POLICY_PATH,
    IMMUTABLE_DENIED_GLOBS,
    IMMUTABLE_DENIED_SEGMENTS,
    READ_TOOLS,
    VALID_MODES,
    WRITE_TOOLS,
    GuardPolicy,
    PolicyEngine,
    PolicyViolationError,
)


def __getattr__(name: str):
    if name == "SafeFsMcpServer":
        from .server import SafeFsMcpServer

        return SafeFsMcpServer
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "DEFAULT_POLICY_PATH",
    "GuardPolicy",
    "IMMUTABLE_DENIED_GLOBS",
    "IMMUTABLE_DENIED_SEGMENTS",
    "PolicyEngine",
    "PolicyViolationError",
    "READ_TOOLS",
    "SafeFsMcpServer",
    "VALID_MODES",
    "WRITE_TOOLS",
    "safe_archive",
    "safe_list",
    "safe_policy_status",
    "safe_read",
    "safe_stat",
    "safe_write_new",
]
