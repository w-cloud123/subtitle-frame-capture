from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

import webview
from PIL import Image


def choose_png(seconds):
    stamp = round(seconds * 1_000_000)
    selected = webview.windows[0].create_file_dialog(
        webview.FileDialog.SAVE, save_filename=f"截图-{stamp}.png", file_types=("PNG 图片 (*.png)",),
    )
    if not selected:
        return None
    path = Path(selected[0])
    if path.suffix.lower() != ".png":
        raise ValueError("请使用 .png 扩展名，再次选择保存位置。")
    return path


def save_png(path, payload):
    # 在目标目录写完后替换，保留写入失败前已有的原文件。
    temporary = NamedTemporaryFile(dir=path.parent, delete=False)
    staged = Path(temporary.name)
    try:
        with temporary:
            temporary.write(payload)
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


def copy_png(payload):
    from System import Action, Exception as DotNetError
    from System.IO import MemoryStream
    from System.Windows.Forms import Clipboard, DataFormats, DataObject

    with Image.open(BytesIO(payload)) as image, BytesIO() as bitmap:
        image.convert("RGB").save(bitmap, format="BMP")
        dib = bitmap.getvalue()[14:]  # 剪贴板 DIB 不含 BMP 文件头。
    errors = []

    def write():
        png_stream = MemoryStream(payload)
        dib_stream = MemoryStream(dib)
        try:
            data = DataObject()
            data.SetData("PNG", False, png_stream)
            data.SetData(DataFormats.Dib, False, dib_stream)
            Clipboard.SetDataObject(data, True, 3, 100)
        except DotNetError as error:
            errors.append(error)
        finally:
            dib_stream.Dispose()
            png_stream.Dispose()

    try:
        webview.windows[0].native.Invoke(Action(write))
    except DotNetError as error:
        raise OSError("无法在窗口线程写入剪贴板") from error
    if errors:
        raise OSError("Windows 剪贴板写入失败") from errors[0]
