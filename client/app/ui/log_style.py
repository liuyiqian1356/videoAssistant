"""Shared highlighting for processing and delivery logs."""
import re

ERROR_TAG = "log_error"
ERROR_COLOR = "#c62828"
SUCCESS_TAG = "log_success"
SUCCESS_COLOR = "#16834b"
_ERROR = re.compile(r"失败|不合格|不可用|错误|异常|无法|超时|\b(?:error|failed|unavailable|timed out)\b", re.I)
_SUCCESS = re.compile(r"已交付|已生成|已完成|已整理|模型调用成功|重试成功|修复完成|切片完成|：完成(?:[，。\s]|$)")
_ZERO_COUNT = re.compile(r"\s*[:：=]?\s*0(?!\d)")


def configure_log(widget):
    widget.tag_configure(ERROR_TAG, foreground=ERROR_COLOR)
    widget.tag_configure(SUCCESS_TAG, foreground=SUCCESS_COLOR)


def log_tags(message):
    message = str(message)
    for match in _ERROR.finditer(message):
        # Successful summaries such as “成功 4，失败 0” stay in the normal color.
        if _ZERO_COUNT.match(message[match.end():]):
            continue
        if message[max(0, match.start() - 3):match.start()].endswith(("无", "没有", "未发现")):
            continue
        return (ERROR_TAG,)
    if _SUCCESS.search(message):
        return (SUCCESS_TAG,)
    return ()
