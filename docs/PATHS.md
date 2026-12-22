# 便携路径接口

阶段 0，对应说明第 9.4、11 节。

```python
from app.core.paths import get_paths

paths = get_paths()
paths.program_dir   # 源码项目根目录；冻结运行时为 exe 所在目录
paths.data_dir      # <程序目录>/data，正式数据
paths.cache_dir     # <程序目录>/data/cache，可再生缓存
paths.models_dir    # <程序目录>/models
paths.ffmpeg        # <程序目录>/bin/ffmpeg.exe
paths.prepare_data_dir()  # 显式创建并检查写入权限，失败提示移动程序
```

模型文件示例：`paths.models_dir / "multilingual-e5-small" / "model.onnx"`。
FFmpeg 使用参数列表调用，例如 `subprocess.run([str(paths.ffmpeg), "-version"], check=True)`；不要拼接 shell 命令或手动添加引号。

路径查询不会创建目录。模型、二进制资源和用户数据分别管理；当前没有删除或清缓存接口，正式数据与原视频不得纳入缓存清理。程序目录不可写时不自动改用用户目录。冻结路径分支已模拟验证，真实 PyInstaller onedir 资源收集及干净 Windows 测试留到阶段 3。

从项目根目录用 `.\.venv\Scripts\python.exe -B -m unittest discover -s tests -v` 验证。`tests/test_paths.py` 自动生成中文和空格路径样例，并实际执行复制后的 FFmpeg；切换目录后，调用方仍需通过正常安装或 Python 模块搜索路径找到 `app`，资源接口不修改 `sys.path`。

## 数据备份与恢复

成功重建之前，程序会检查本集的人工修正。仍能按时间和原始文字匹配的修正会保留。匹配失败会停止重建并保留整个旧库。重建含修正的集时，程序在 data/backups 保存一份已检查的索引副本。

独立 ASS 版第一次向 v1 或 v2 索引写入 ASS 时，需要确认备份并升级到 v3。两套便携包请分别解压到各自目录。旧版硬字幕可打开原版本的备份。

要使用备份，先退出所有打开该索引的台词检索窗口。将现在的 data/subtitle-index.sqlite3 移到另一个位置留存，再把选择的备份复制为 data/subtitle-index.sqlite3。打开程序后核对作品、集数和人工修正。恢复后显示的是备份时间点的内容。

## RC.3 桌面导入与重新定位

同盘或同一网络共享内的文件仍按程序目录存相对路径。跨盘或不同共享的文件在本地索引中存完整路径。已有索引无需转换，移动程序时不要改变外接盘的盘符。找不到视频时，可从候选画面重新定位。未连接的盘会导致该盘上的文件无法参与重复检查，但不阻止导入其他可读文件。

索引和备份可能包含用户名、共享名称及文件夹名称。向他人提供诊断材料前，请先移除这些信息。

外挂 ASS 文件也按上述规则单独记录。重新定位视频不会更新字幕文件位置，请保留原字幕路径。
