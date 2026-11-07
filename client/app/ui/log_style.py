"""Shared highlighting for processing and delivery logs."""
import re

ERROR_TAG = "log_error"
ERROR_COLOR = "#c62828"
_ERROR = re.compile(r"失败|不可用|错误|异常|无法|超时|\b(?:error|failed|unavailable|timed out)\b", re.I)
_ZERO_COUNT = re.compile(r"\s*[:：=]?\s*0(?!\d)")


def configure_log(widget):
    widget.tag_configure(ERROR_TAG, foreground=ERROR_COLOR)


def log_tags(message):
    message = str(message)
    for match in _ERROR.finditer(message):
        # Successful summaries such as “成功 4，失败 0” stay in the normal color.
        if _ZERO_COUNT.match(message[match.end():]):
            continue
        if message[max(0, match.start() - 3):match.start()].endswith(("无", "没有", "未发现")):
            continue
        return (ERROR_TAG,)
    return ()
