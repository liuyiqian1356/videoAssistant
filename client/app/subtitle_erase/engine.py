from ..process_utils import managed_popen
"""Bounded per-frame subtitle repair; preserve unmasked pixels before encoding."""
from pathlib import Path
from fractions import Fraction
from contextlib import suppress
import hashlib
import json
import os
import subprocess
import tempfile
import threading
import time

_MODEL_HASH = '7df918ac3921d3daf0aae1d219776cf0dc4e4935f035af81841b40adcf74fdf2'
_lock = threading.Lock()
_model = None
_model_device = None
_ocr = None


def resources(device='auto', log=lambda _:None):
    global _model, _ocr, _model_device
    import onnxruntime as ort
    from rapidocr import RapidOCR
    if _model is None or _model_device != device:
        path = Path(__file__).resolve().parents[1]/'assets/models/lama.onnx'
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != _MODEL_HASH:
            raise RuntimeError('字幕修复模型缺失或校验失败，请重新安装完整客户端')
        from .acceleration import Inference
        _model = Inference(path,device,log,ort)
        _model_device = device
    if hasattr(_model, 'log'):_model.log = log
    if hasattr(_model, 'provider'):log('当前字幕修复后端：'+_model.provider)
    if _ocr is None:
        _ocr = RapidOCR()
    return _model, _ocr


def text_boxes(engine, image):
    result = engine(image)
    if getattr(result, 'txts', None) is None:
        return []
    rows = []
    for box, text, score in zip(result.boxes, result.txts, result.scores):
        if len(str(text).strip()) >= 2 and float(score) >= .5:
            rows.append((str(text).strip(), box))
    return rows


def repair_frame(frame, model, ocr, top, bottom, temporal=None):
    import cv2
    import numpy as np
    height, width = frame.shape[:2]
    y0, y1 = int(height*top/100), int(height*bottom/100)
    if y1-y0<8:
        raise ValueError('字幕识别区域不足8像素高，请扩大顶部/底部范围')
    band = frame[y0:y1]
    rows = text_boxes(ocr, band)
    if not rows:
        if temporal is not None:temporal.reset()
        return frame, 0, []
    # Keep enough surrounding context, without shrinking the whole portrait.
    context_top = max(0, y0-int(height*.12))
    context_bottom = min(height, y1+int(height*.06))
    original = frame[context_top:context_bottom]
    mask = np.zeros(original.shape[:2], np.uint8)
    for _, box in rows:
        points = np.asarray(box, dtype=np.int32).copy()
        points[:, 1] += y0-context_top
        cv2.fillPoly(mask, [points], 255)
    pad = max(3, round(height/240))
    mask = cv2.dilate(mask, np.ones((pad*2+1, pad*2+1), np.uint8))
    output = frame.copy()
    crop = original.copy()
    residual = []
    for attempt in range(2):
        image = cv2.resize(crop[:, :, ::-1], (512,512)).astype(np.float32)/255
        small_mask = cv2.resize(mask, (512,512), interpolation=cv2.INTER_NEAREST).astype(np.float32)/255
        predicted = model.run(None, {'image': image.transpose(2,0,1)[None],
                                     'mask': small_mask[None,None]})[0]
        if not np.isfinite(predicted).all():
            raise RuntimeError('字幕修复模型返回无效像素')
        patch = cv2.resize(predicted[0].transpose(1,2,0), (width, original.shape[0]))[:, :, ::-1]
        # Two-pixel feather; all pixels outside expanded mask remain original.
        alpha = cv2.GaussianBlur(mask.astype(np.float32)/255, (5,5), 0)
        alpha[mask>0] = 1
        crop = np.clip(original*(1-alpha[:,:,None])+patch*alpha[:,:,None],0,255).astype(np.uint8)
        output[context_top:context_bottom] = crop
        residual = text_boxes(ocr, output[y0:y1])
        if not residual:
            break
        if attempt == 0:
            for _, box in residual:
                points = np.asarray(box,dtype=np.int32).copy()
                points[:,1] += y0-context_top
                cv2.fillPoly(mask,[points],255)
            mask = cv2.dilate(mask,np.ones((7,7),np.uint8))
    if temporal is not None:
        if residual:
            temporal.reset()
        else:
            signature=tuple(text for text,_ in rows)
            stabilized=temporal.apply(original,crop,mask,signature)
            if temporal.last_used:
                output[context_top:context_bottom]=stabilized
                if text_boxes(ocr,output[y0:y1]):
                    # Do not propagate a repair that introduces readable text.
                    output[context_top:context_bottom]=crop
                    temporal.remember(original,crop,mask,signature)
                    temporal.last_used=False
                    temporal.blended_frames-=1
                    temporal.rejected_frames+=1
    return output, len(rows), [text for text, _ in residual]


def _stop(process):
    if process and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def erase_video(source, target, settings, should_stop, log, progress, report_path):
    from ..dedup.processor import ProcessingCancelled, probe, quality_args
    from ..media_tools import executable
    from ..process_utils import hidden_process_options
    import numpy as np
    while not _lock.acquire(timeout=.2):
        if should_stop():
            raise ProcessingCancelled()
    decoder = encoder = None
    temporal = None
    report = dict(status='running', engine='LaMa ONNX + RapidOCR', frames=0,
                  repaired_frames=0, text_regions=0, residual_frames=0, samples=[],
                  region_percent=[settings.subtitle_top,settings.subtitle_bottom],temporal_enabled=settings.subtitle_temporal)
    try:
        if should_stop():
            raise ProcessingCancelled()
        if settings.subtitle_temporal:
            from .temporal import TemporalStabilizer
            temporal = TemporalStabilizer()
        model, ocr = resources(settings.subtitle_device,log)
        info = probe(source)
        rate = Fraction(info['frame_rate'])
        if not 0 < float(rate) <= 240:
            raise ValueError('字幕擦除不支持当前帧率')
        width, height = info['width'], info['height']
        ffmpeg = executable('ffmpeg')
        log(f'整片字幕擦除：LaMa 本地修复，识别区域 {settings.subtitle_top}～{settings.subtitle_bottom}%，逐帧检查；实际计算后端见上方日志')
        with tempfile.TemporaryFile() as decode_errors, tempfile.TemporaryFile() as encode_errors:
            decoder = managed_popen([ffmpeg,'-v','error','-nostdin','-i',str(source),'-an',
                '-vf',f'fps={rate}','-pix_fmt','bgr24','-f','rawvideo','pipe:1'],
                stdout=subprocess.PIPE,stderr=decode_errors,**hidden_process_options())
            encoder = managed_popen([ffmpeg,'-v','error','-nostdin','-y','-f','rawvideo',
                '-pix_fmt','bgr24','-s',f'{width}x{height}','-r',str(rate),'-i','pipe:0',
                '-i',str(source),'-map','0:v:0','-map','1:a:0?','-c:v','libx264',
                *quality_args(max(settings.bitrate_mbps,info['bit_rate']/1e6),settings.encoder_preset),
                '-pix_fmt','yuv420p','-c:a','copy','-movflags','+faststart',str(target)],
                stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=encode_errors,**hidden_process_options())
            last = -1
            while True:
                if should_stop():
                    raise ProcessingCancelled()
                raw = bytearray()
                while len(raw) < width*height*3:
                    chunk = decoder.stdout.read(width*height*3-len(raw))
                    if not chunk:
                        break
                    raw.extend(chunk)
                if not raw:
                    break
                if len(raw) != width*height*3:
                    raise RuntimeError('字幕擦除读取到不完整的视频帧')
                frame = np.frombuffer(raw,np.uint8).reshape(height,width,3)
                fixed, count, residual = repair_frame(frame, model, ocr, settings.subtitle_top,settings.subtitle_bottom, temporal=temporal)
                report['frames'] += 1
                report['text_regions'] += count
                report['repaired_frames'] += bool(count)
                if residual:
                    report['residual_frames'] += 1
                    if len(report['samples']) < 30:
                        report['samples'].append(dict(seconds=(report['frames']-1)/float(rate),text=residual))
                try:
                    encoder.stdin.write(fixed.tobytes())
                except BrokenPipeError:
                    encode_errors.seek(0)
                    raise RuntimeError('字幕擦除编码失败：'+encode_errors.read().decode('utf-8','replace')[-2000:])
                percent = min(99,int(report['frames']/float(rate)/info['duration']*100))
                if percent != last:
                    progress(percent)
                    if percent%5 == 0:
                        log(f'字幕擦除进度 {percent}%，已修复 {report["repaired_frames"]} 帧')
                    last = percent
            encoder.stdin.close()
            for process, errors, stage in ((decoder,decode_errors,'解码'),(encoder,encode_errors,'编码')):
                while process.poll() is None:
                    if should_stop():
                        raise ProcessingCancelled()
                    time.sleep(.1)
                if process.returncode:
                    errors.seek(0)
                    raise RuntimeError(f'字幕擦除{stage}失败：'+errors.read().decode('utf-8','replace')[-2000:])
        if not report['frames']:
            raise RuntimeError('字幕擦除未处理任何视频帧')
        if report['residual_frames']:
            raise RuntimeError(f'字幕擦除后仍有 {report["residual_frames"]} 帧识别到文字，详见 {report_path}')
        rendered = probe(target)
        if abs(rendered['duration']-info['duration']) > max(.3,2/float(rate)):
            raise RuntimeError('字幕擦除输出时长不匹配')
        if info['has_audio'] and not rendered['has_audio']:
            raise RuntimeError('字幕擦除输出缺少音轨')
        from ..dedup.encoding import check_rate
        check_rate(rendered)
        if temporal is not None:
            log(f'字幕时序稳定已完成：融合 {temporal.blended_frames} 帧，跳过不可靠对齐 {temporal.rejected_frames} 帧')
        report['status'] = 'complete'
        log(f'整片字幕擦除已完成：检查 {report["frames"]} 帧，修复 {report["repaired_frames"]} 帧；检测区域外的文字未处理')
    except BaseException as error:
        report['status'] = 'cancelled' if isinstance(error,ProcessingCancelled) else 'failed'
        report['error'] = str(error)
        raise
    finally:
        if hasattr(_model, 'diagnostics'):report['inference'] = _model.diagnostics()
        if temporal is not None:
            report['temporal_blended_frames']=temporal.blended_frames
            report['temporal_rejected_frames']=temporal.rejected_frames
        _stop(decoder)
        _stop(encoder)
        if decoder and decoder.stdout:
            decoder.stdout.close()
        if encoder and encoder.stdin and not encoder.stdin.closed:
            with suppress(OSError):
                encoder.stdin.close()
        try:
            path = Path(report_path)
            temporary = path.with_suffix('.writing')
            temporary.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            os.replace(temporary,path)
        finally:
            _lock.release()
