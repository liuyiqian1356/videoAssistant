"""One retry budget per logical model task, including response validation."""
from __future__ import annotations
import copy
import io
import time
import threading
from PIL import Image
from .providers import ProviderError, ChatClient, VolcengineImageClient

MAX_RETRIES = 3

class ModelTaskFailed(ProviderError):
    def __init__(self, reason, attempts):
        self.attempts = attempts
        super().__init__((f"首次调用后已重试 {attempts - 1} 次仍未完成" if attempts>1 else "本次调用未完成")+f" — {reason}")

class ModelTaskCancelled(ProviderError):
    pass

def _wait_retry(seconds, should_stop):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if should_stop():
            return False
        time.sleep(min(.1, max(0, until - time.monotonic())))
    return not should_stop()

def single_attempt(client):
    # Clone real transports only; retain fake clients' state in tests and relay clients.
    if isinstance(client, ChatClient):
        client = copy.copy(client)
        client.attempts = 1
    elif isinstance(client, VolcengineImageClient):
        client = copy.copy(client)
        client.client = single_attempt(client.client)
    return client

def run_model_task(action, *, label="模型任务", log=lambda *_: None,
                   should_stop=lambda: False, wait=None, model_client=None, max_retries=None):
    wait = wait or _wait_retry
    model_context = ""
    if isinstance(getattr(model_client, "route_info", None), dict):
        from .routing import route_label
        model_context = f"；调用模型：{route_label(model_client)}"
    retries=MAX_RETRIES if max_retries is None else max_retries
    for attempt in range(retries + 1):
        if should_stop():
            raise ModelTaskCancelled("模型任务已停止")
        try:
            finished = threading.Event()
            started = time.monotonic()
            def heartbeat(event=finished, clock=started, attempt_number=attempt+1):
                while not event.wait(15):
                    elapsed = round(time.monotonic()-clock)
                    timeout = getattr(model_client, 'timeout', None) or getattr(getattr(model_client, 'client', None), 'timeout', None)
                    budget = f'；本次请求上限 {timeout} 秒' if timeout else ''
                    log('delivery', f'{label}：第 {attempt_number} 次请求仍在等待，已用时 {elapsed} 秒{budget}{model_context}')
            threading.Thread(target=heartbeat, daemon=True).start()
            try:
                result = action()
            finally:
                finished.set()
            if should_stop():
                raise ModelTaskCancelled("模型任务已停止")
            if model_context:
                outcome = f"第 {attempt} 次重试成功" if attempt else "模型调用成功"
                log("delivery", f"{label}：{outcome}{model_context}")
            elif attempt:
                log("delivery", f"{label}：第 {attempt} 次重试成功")
            return result, attempt + 1
        except ModelTaskCancelled:
            raise
        except Exception as exc:
            if should_stop():
                raise ModelTaskCancelled("模型任务已停止") from exc
            reason = str(exc).split("；原始内容：", 1)[0][:700] + model_context
            if attempt == retries or getattr(exc,'retryable',True) is False:
                failure=ModelTaskFailed(reason,attempt+1)
                failure.retryable=getattr(exc,'retryable',True);failure.status=getattr(exc,'status',None)
                raise failure from exc
            log("delivery", f"{label}：本次未完成，将重试 {attempt + 1}/{retries} — {reason}")
            if not wait(min(2 ** attempt, 4), should_stop):
                raise ModelTaskCancelled("模型任务已停止") from exc

def generate_image(client, prompt, *, log=lambda *_: None, should_stop=lambda: False, **kwargs):
    client = single_attempt(client)
    def action():
        payload = client.generate(prompt, **kwargs)
        with Image.open(io.BytesIO(payload)) as image:
            image.verify()
        return payload
    return run_model_task(action, label="AI 图片生成", log=log, should_stop=should_stop,
                          model_client=client)[0]
