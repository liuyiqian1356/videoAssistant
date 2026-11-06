# app/jianying — 剪映自动化（架子，未在真实环境测过）

## 现状：测过什么，没测过什么

- **测过**：`controller.py`/`workflow.py` 的步骤编排和错误处理逻辑——用 `tests/fake_jianying_backend.py` 这个不需要 Windows 的假后端，跑了 `tests/test_jianying_workflow.py` 五个场景（正常走完全部步骤、素材文件不存在时在碰后端之前就报错、某个控件找不到时在正确的那一步停下并写诊断快照、导出超时正确判定为失败、selector 配置文件缺字段时报错），全部通过。这证明"骨架"本身逻辑是对的。
- **完全没测过**：`pywinauto_backend.py`——这是唯一真正会去操作剪映窗口的文件，依赖 `pywinauto` 库（Windows-only，这台开发机是 macOS，装不了也跑不了），而且 `app/jianying/selectors.template.json` 里的控件名全是占位猜测，**不是**从真实剪映窗口里抓出来的。没有 Windows + 真实剪映环境之前，这部分只是"看起来应该对"的代码，没有任何验证。

## 架构为什么这么设计

`controller.py`/`workflow.py` 不直接调用 `pywinauto`，而是依赖一个很窄的接口 `backend.UIBackend`（launch/find_window/find_control/click/type_text/wait_until/screenshot/dump_tree）。好处：
1. 编排逻辑（先干什么、失败了怎么办、什么时候该报哪个错误）可以用一个假后端在任何机器上测，不用每次改代码都要开一台 Windows 虚拟机。
2. 真正的 Windows 实现 (`pywinauto_backend.py`) 坏了/要换一套自动化库（比如换成更底层的 Win32 API 或者别的 UI automation 方案），只用换这一个文件，`controller.py` 不用动。

控件选择器（按钮叫什么名字、是什么控件类型）单独放 `selectors.json`，不写死在代码里——剪映作为商业桌面软件会持续更新，UI 控件的名字/结构随时可能变，选择器改了只用改一个 JSON 文件，不用重新发版客户端代码。

## 拿到 Windows + 剪映环境之后，你要做的事（按顺序）

1. **装依赖**：`pip install pywinauto`（Windows-only，`requirements.txt` 里已经标注了）。
2. **抓真实选择器**：装一个微软的 [Accessibility Insights for Windows](https://accessibilityinsights.io/)（免费工具，专门用来看 Windows 应用的 UI Automation 树），打开剪映专业版，找到"开始创作"/"导入"/"导出"等按钮的真实 `control_type` 和 `name`。也可以直接用 pywinauto 自带的 `window.print_control_identifiers()`——先随便连上剪映窗口跑一下这个方法，终端会把整棵控件树打出来，比截图工具更直接。
3. 把抓到的真实值填进 `app/jianying/selectors.template.json`，复制一份（去掉 `_readme` 字段）到 `~/.config/AppNamePlaceholder/jianying_selectors.json`（Windows 下是 `%APPDATA%\AppNamePlaceholder\jianying_selectors.json`，看 `app/ui/jianying_panel.py` 里 `SELECTOR_CONFIG_PATH` 的定义）。
4. 跑一次最简单的手动流程（开剪映 → 点"开始创作"），确认 `find_window`/`find_control`/`click` 这几个最基础的操作真的能用，再逐步往后验证 `import_media`/`export`。**大概率第一次就会卡住**——`controller.import_media()` 里已经写了注释，真实的素材导入是走系统文件选择对话框，不是文本输入框，这部分的 backend 方法现在还是占位，需要你实测后告诉我真实的交互方式（是弹出 Windows 原生"打开文件"对话框？还是剪映自己画的导入面板？）我再补上。
5. 每一步失败时，`controller.py` 会自动把截图和控件树存到 `diagnostics_dir`（UI 面板里是 `jianying_selectors.json` 同目录下的 `diagnostics/` 文件夹）——用这些文件而不是靠猜来定位具体是哪个选择器错了。

## 已知会卡住/需要你补的地方

- `import_media` 的真实交互方式（见上）。
- 导出耗时可能很长（渲染视频），`export()` 里 `wait_until` 的超时现在写死 600 秒，实际项目长度/特效复杂度可能需要更长，等你有真实项目再调。
- 完全没涉及"时间线编排"（把素材拖到时间线、分镜怎么排、加字幕/特效）——这是功能上最复杂的部分，参考软件里对应 `jianying.audio_layout`/`jianying.effects`/`jianying.subtitles` 这一大块，这次的架子只搭到"导入素材 → 直接导出"，时间线编排作为下一步单独做。
