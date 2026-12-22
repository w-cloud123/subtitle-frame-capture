# 台词检索

记得一句台词，却想不起它在哪一集？把本地视频建成台词库，输入原话或大意，就能回到对应画面，逐帧挑选并保存截图。

**Windows x64 · 便携整合版 · v0.1.1-unified-rc.3 预发布**

[下载 Windows 桌面包](https://github.com/w-cloud123/subtitle-frame-capture/releases/download/v0.1.1-unified-rc.3/SubtitleTool-Desktop.zip)　·　[全部附件与校验值](https://github.com/w-cloud123/subtitle-frame-capture/releases/tag/v0.1.1-unified-rc.3)　·　[使用指南](https://github.com/w-cloud123/subtitle-frame-capture/blob/v0.1.1-unified-rc.3/GUIDE.md)

首次使用只需下载 **SubtitleTool-Desktop.zip**。包内已包含识别和检索模型。完整解压到可写目录，双击 **台词检索.exe**。如系统提示缺少运行环境，请安装 [WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)。

## 从第一集到第一张截图

1. 点击「导入视频」，填写作品和集数。建议先用一集确认效果。
2. 按下表选择字幕来源，点击「开始建库」。同一个库可以收录不同来源的集数。
3. 输入台词或大意。例如用「事情办妥了」查找「计划已经完成」。也可以按作品和集数缩小范围，或打开「台词浏览」。
4. 点击「预览截图」，用前一帧、后一帧选画面。需要保留完整画幅时取消「裁掉黑边」，然后复制图片或保存 PNG。

| 片源 | 选择 | 建库前的操作 |
| --- | --- | --- |
| 字幕固定在画面中 | 硬字幕（OCR） | 跳到有对白的位置，框住字幕区域，点击「体检字幕」 |
| 视频中可以切换的 ASS 字幕 | 内嵌 ASS 轨 | 根据语言和轨道名称选中对应轨道 |
| 视频之外的 .ass 文件 | 外挂 ASS | 选择与这一集时间轴匹配的字幕文件 |

暂不直接导入 SRT、PGS 等字幕轨。ASS 截图会渲染字幕样式，缺少原字体时可能使用替代字体。硬字幕识别耗时取决于片长、字幕变化和电脑性能。

## 保存与迁移

- **请保留原视频和外挂字幕。** 台词库保存文本和时间信息，截图时仍需读取文件。跨盘导入会记录完整路径，外接盘请尽量保持盘符不变。
- 原视频移动后，可从预览中重新定位并确认。外挂 ASS 的路径需要单独保留。
- 更新前退出程序，备份整个 data 文件夹，再将新包解压到独立目录。整合版新库使用 v3。旧库升级后，硬字幕旧版无法直接打开，请保留升级前的副本。
- 模型缺失时，从同一发布页下载 SubtitleTool-Models.zip。请勿混用历史分版的同名附件。

## 开发与反馈

[整合版源码](https://github.com/w-cloud123/subtitle-frame-capture/tree/v0.1.1-unified-rc.3) · [构建与测试](https://github.com/w-cloud123/subtitle-frame-capture/blob/v0.1.1-unified-rc.3/BUILD.md) · [MIT 许可证](LICENSE)

桌面包内的第三方组件和模型按各自许可分发，详见 licenses 和 bin/LICENSE。对应的 FFmpeg 源码随版本提供。

反馈问题时请附版本、字幕来源、操作步骤和错误提示。分享日志前请隐去用户名、片名及完整路径。
