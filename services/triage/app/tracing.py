"""Optional LangSmith tracing. Off unless LANGSMITH_TRACING=true and LANGSMITH_API_KEY is set.

Privacy (CLAUDE.md rule 4): a span receives only what the caller passes in explicitly, and the pipeline passes
ids, counts, labels and the REDACTED text. Raw message text, sender addresses and phone numbers never go in.
A tracing failure must never break triage: every call into the SDK is wrapped and ignored on error.
"""
from __future__ import annotations

import os
from contextlib import contextmanager


class Rec:
    """What a span will report as its outputs."""

    def __init__(self) -> None:
        self.outputs: dict = {}

    def set(self, **kw) -> None:
        self.outputs.update(kw)


def enabled() -> bool:
    return os.getenv("LANGSMITH_TRACING", "").lower() == "true" and bool(os.getenv("LANGSMITH_API_KEY"))


def _tags() -> list[str]:
    return [f"env:{os.getenv('APP_ENV', 'local')}", f"phase:{os.getenv('ACTIVE_PHASE', 'gated')}",
            f"commit:{os.getenv('GIT_COMMIT', 'dev')}"]


def _open(name: str, run_type: str, inputs: dict, metadata: dict):
    """Returns (context manager, run) or (None, None). Isolated so tests can replace it with a recorder."""
    import langsmith as ls
    cm = ls.trace(name=name, run_type=run_type, inputs=inputs, tags=_tags(), metadata=metadata,
                  project_name=os.getenv("LANGSMITH_PROJECT") or None)
    return cm, cm.__enter__()


@contextmanager
def span(name: str, run_type: str = "chain", inputs: dict | None = None, metadata: dict | None = None):
    rec = Rec()
    if not enabled():
        yield rec
        return
    cm = run = None
    try:
        cm, run = _open(name, run_type, dict(inputs or {}), dict(metadata or {}))
    except Exception:
        cm = None
    try:
        yield rec
    except BaseException as exc:
        if cm is not None:
            try:
                if rec.outputs:
                    run.end(outputs=rec.outputs)
                cm.__exit__(type(exc), exc, exc.__traceback__)
            except Exception:
                pass
        raise
    else:
        if cm is not None:
            try:
                run.end(outputs=rec.outputs)
                cm.__exit__(None, None, None)
            except Exception:
                pass


class Reported(Exception):
    """A failure that was handled elsewhere: it is raised only inside the span, so the trace shows as an error."""


def event(name: str, inputs: dict | None = None, outputs: dict | None = None, error: str | None = None) -> None:
    """One finished step as its own trace. With `error` it is red in LangSmith. Never raises."""
    try:
        with span(name, inputs=inputs) as rec:
            rec.set(**(outputs or {}))
            if error:
                raise Reported(error)
    except Reported:
        pass


def flush() -> None:
    """Send what is waiting. For short programs, which would otherwise end before the background sender does."""
    if not enabled():
        return
    try:
        from langsmith.run_trees import get_cached_client
        get_cached_client().flush()
    except Exception:
        pass


def load_env(path) -> None:
    """LANGSMITH_* settings from .env, for programs that Docker does not start. No other setting is read."""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return
    for line in lines:
        key, eq, val = line.partition("=")
        val = val.split(" #")[0].strip()
        if eq and key.startswith("LANGSMITH_") and val and not val.startswith("#"):
            os.environ.setdefault(key, val)
