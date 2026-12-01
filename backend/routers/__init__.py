"""API route packages for WeaveAI v2 and HAVEN Trade AI v3."""

__all__ = ["v2_router"]


def __getattr__(name: str):
    if name == "v2_router":
        from .v2 import router

        return router
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
