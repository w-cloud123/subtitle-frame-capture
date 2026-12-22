# 台词检索整合版构建说明

对应 v0.1.1-unified-rc.3。使用 Windows x64、Python 3.12 和独立虚拟环境。在源码根目录执行以下命令。

```powershell
python -m pip install -r requirements.lock.txt -r packaging/requirements-build.txt
```

从同一版本的桌面包复制 bin 和 models 目录到源码根目录。bin 中应包含 ffmpeg.exe、ffprobe.exe、libfribidi-0.dll、LICENSE 和 README.txt。自行构建媒体工具时请参阅同版 FFmpeg 源码包及 packaging/build_ffmpeg_ass.sh。不要复制旧 data。OCR 模型由 rapidocr_onnxruntime 依赖提供。

```powershell
python -m unittest discover -s tests -v
python -m PyInstaller --distpath dist --workpath build packaging/SubtitleTool.spec -- --model-recovery-release https://github.com/w-cloud123/subtitle-frame-capture/releases/download/v0.1.1-unified-rc.3
```

输出为 dist/SubtitleTool-Desktop 和 dist/SubtitleTool-Models.zip。版本变化时同步更新恢复地址，使用本次构建生成的模型包与清单。在线恢复需要对应发布附件可访问。
