# app/storyboard — 现有视频的分镜/OCR/字幕分析

和 `app/ai_storyboard`（用 AI 生成一份全新的分镜脚本）是两个不同的功能，别搞混：这个模块拿一段**已经存在**的视频，分析它的结构——切了几个场景、每个场景画面上有什么文字、说了什么话。

## 架构

```
ffmpeg_tools.py   最底层：探测分辨率/时长、抓帧、抽音频、场景切点检测——全是 subprocess 调 ffmpeg/ffprobe
scene_detect.py   把场景切点转成一串不重不漏的 Scene 时间段
frames.py         每个场景抓一帧代表画面，复用 app.ocr_rename.engine.extract_text 做 OCR（不是重新接一套 OCR）
transcript.py     本地 Whisper（faster-whisper）转写音频，按需懒加载
pipeline.py       串起来：切场景 → 抓帧+OCR → 转写 → 组装结果，带 on_progress 回调给 UI 用
export.py         导出成 .docx 分镜报告（python-docx，和 app.cost_report.word_export 同一套路）
```

## 测过什么

**这是这次开发里测得最扎实的一个模块，没有用任何假数据/假后端**——这台 Mac 上 ffmpeg、RapidOCR、faster-whisper 全都是真的能跑的，所以干脆真跑了一遍完整链路：

1. 用 PIL 画两张纯色图（红底"SCENE ONE"、蓝底"SCENE TWO"），各转成 2 秒视频片段再拼接成一个 4 秒的测试视频。
2. 用 macOS 自带的 `say` 命令合成了一段真人听感的语音（"Scene one shows a red background. Scene two shows a blue background."），混进视频的音轨。
3. 跑 `analyze_video()`：真实场景检测 → 真实 RapidOCR 识别每个场景的关键帧 → 真实 faster-whisper（tiny 模型）转写音频。
4. 断言：切出了 2 个场景、第一段 OCR 读到"ONE"、第二段读到"TWO"、转写文本里包含"red"和"blue"。**全部真实通过**，不是语法检查或假数据。
5. 额外测了 Word 导出：真导出 `.docx`，用 `python-docx` 读回来确认场景文字、时间戳、嵌入的关键帧图片（2 张）都在。

跑测试：`python3 tests/test_storyboard_pipeline.py`（从 `client/` 目录跑）。

## 过程中踩到的真 bug，供参考

**场景检测阈值完全不是想象中那样**。代码一开始用的是网上常见的"0.4 是典型场景切换阈值"这个经验值，结果连"纯红色突变成纯蓝色"这种最极端、最明显的硬切都检测不出来——实测这条硬切的 ffmpeg `scene` 分数只有 0.25~0.3，比 0.4 还低。说明 ffmpeg 的 scene 分数不是简单的"画面变了多少"，这个经验阈值是针对真实视频（有纹理、有运动、有压缩噪声）调出来的，纯色合成素材的分数反而更低。**改成了默认 0.2**，但这仍然只是针对这一个合成测试用例验证过的值——**拿你的真实素材测的时候，大概率需要重新调这个阈值**，`pipeline.py`/`scene_detect.py` 里都留了参数。

## 已知局限

- 转写用的是 `faster-whisper`（本地模型，不用 API Key，但首次用某个尺寸的模型会联网下载一次模型文件，之后离线可用）。模型越大越准但越慢、下载体积越大，`transcript.py` 默认 `small`，UI 面板里可以选 tiny/base/small/medium。
- 一个场景只抓中间点一帧代表画面，如果场景内容本身有明显变化（比如慢镜头内还有二次构图），这一帧未必有代表性。
- 没有测试过长视频（几十分钟以上）的性能和内存表现，这次测试素材只有 4 秒。
