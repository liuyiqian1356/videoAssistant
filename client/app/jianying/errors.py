class JianYingError(Exception):
    """Base class for everything in this package."""


class LaunchError(JianYingError):
    """Could not start or attach to the 剪映专业版 process."""


class WindowNotFoundError(JianYingError):
    """A window we expected to appear (within timeout) never did."""


class ControlNotFoundError(JianYingError):
    """A named control/button/field from selectors.json wasn't found in
    the current window -- almost always means JianYing shipped a UI
    update and that selector needs re-capturing (see diagnostics.py)."""


class WorkflowStepError(JianYingError):
    """A workflow step failed; .step names which one for the caller/UI to
    show, .cause is the underlying JianYingError."""

    def __init__(self, step: str, cause: Exception):
        super().__init__(f"step {step!r} failed: {cause}")
        self.step = step
        self.cause = cause
