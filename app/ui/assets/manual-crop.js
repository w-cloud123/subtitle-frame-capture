const cropDialog = document.getElementById('manual-crop-dialog');
const cropClose = document.getElementById('manual-crop-close');
const cropRatio = document.getElementById('manual-crop-ratio');
const cropSurface = document.getElementById('manual-crop-surface');
const cropImage = document.getElementById('manual-crop-image');
const cropBox = document.getElementById('manual-crop-box');
const cropConfirm = document.getElementById('manual-crop-confirm');
const cropCopy = document.getElementById('manual-crop-copy');
const cropSave = document.getElementById('manual-crop-save');
const cropStatus = document.getElementById('manual-crop-status');
let cropFrame = null;
let cropRect = null;
let cropDrag = null;
let cropBusy = false;

function showCropStatus(message, error = false) {
  cropStatus.textContent = message;
  cropStatus.classList.toggle('error', error);
}

function updateCropControls() {
  cropRatio.disabled = cropBusy || !cropFrame?.size;
  cropConfirm.disabled = cropBusy || !cropRect;
  cropCopy.disabled = cropSave.disabled = cropConfirm.disabled || !cropConfirm.checked;
}

function drawCrop(left, top, width, height) {
  const [frameWidth, frameHeight] = cropFrame.size;
  left = Math.max(0, Math.min(frameWidth - width, Math.round(left)));
  top = Math.max(0, Math.min(frameHeight - height, Math.round(top)));
  const edges = [left, top, left + width, top + height];
  if (cropRect && edges.every((edge, index) => edge === cropRect[index])) return;
  cropRect = edges;
  Object.assign(cropBox.style, {
    left: `${100 * left / frameWidth}%`,
    top: `${100 * top / frameHeight}%`,
    width: `${100 * width / frameWidth}%`,
    height: `${100 * height / frameHeight}%`,
  });
  cropConfirm.checked = false;
  showCropStatus(`${width} × ${height} 像素`);
  updateCropControls();
}

function centerCrop() {
  const [frameWidth, frameHeight] = cropFrame.size;
  const [ratioWidth, ratioHeight] = cropRatio.value.split(':').map(Number);
  const multiple = Math.floor(Math.min(frameWidth / ratioWidth, frameHeight / ratioHeight));
  cropRect = null;
  cropBox.hidden = multiple === 0;
  if (!multiple) {
    showCropStatus('画面太小，无法按此比例裁剪。请换个比例。', true);
    updateCropControls();
    return;
  }
  const width = multiple * ratioWidth;
  const height = multiple * ratioHeight;
  drawCrop((frameWidth - width) / 2, (frameHeight - height) / 2, width, height);
}

manualCropOpen.addEventListener('click', async () => {
  const {searchId, rank, number} = selection;
  const time = currentTime;
  const frame = {args: [searchId, rank, number, time]};
  cropFrame = frame;
  cropRect = cropDrag = null;
  cropConfirm.checked = false;
  cropSurface.hidden = true;
  cropRatio.value = '1:1';
  updateCropControls();
  showCropStatus('正在读取原画面…');
  cropDialog.showModal();
  try {
    const response = await window.pywebview.api.crop_source(...frame.args, currentFrameDigest);
    if (cropFrame !== frame) return;
    if (response.error) {
      showCropStatus(response.error, true);
      return;
    }
    cropImage.src = response.image;
    await cropImage.decode();
    if (cropFrame !== frame) return;
    frame.size = response.size;
    frame.sha256 = response.frame_sha256;
    cropSurface.hidden = false;
    centerCrop();
  } catch (error) {
    console.error(error);
    if (cropFrame === frame) showCropStatus('无法加载裁剪画面。请关闭窗口后重试。', true);
  }
});

cropClose.addEventListener('click', () => cropDialog.close());
cropDialog.addEventListener('cancel', event => {
  if (cropBusy) event.preventDefault();
});
cropDialog.addEventListener('close', () => {
  cropFrame = cropRect = cropDrag = null;
  cropImage.removeAttribute('src');
  if (!manualCropOpen.disabled && !previewPanel.hidden) manualCropOpen.focus();
});
cropRatio.addEventListener('change', centerCrop);
cropConfirm.addEventListener('change', updateCropControls);

cropBox.addEventListener('pointerdown', event => {
  if (event.button !== 0 || cropBusy || cropDrag) return;
  const bounds = cropImage.getBoundingClientRect();
  cropDrag = {id: event.pointerId, x: event.clientX, y: event.clientY, bounds, box: cropRect};
  cropSurface.setPointerCapture(event.pointerId);
  event.preventDefault();
});
cropSurface.addEventListener('pointermove', event => {
  if (cropDrag?.id !== event.pointerId) return;
  const [left, top, right, bottom] = cropDrag.box;
  const [width, height] = cropFrame.size;
  drawCrop(left + (event.clientX - cropDrag.x) * width / cropDrag.bounds.width,
    top + (event.clientY - cropDrag.y) * height / cropDrag.bounds.height, right - left, bottom - top);
});
cropSurface.addEventListener('lostpointercapture', () => { cropDrag = null; });
cropSurface.addEventListener('keydown', event => {
  const directions = {ArrowLeft: [-1, 0], ArrowUp: [0, -1], ArrowRight: [1, 0], ArrowDown: [0, 1]};
  const direction = directions[event.key];
  if (!direction || !cropRect || cropBusy) return;
  const [left, top, right, bottom] = cropRect;
  const step = event.shiftKey ? 10 : 1;
  drawCrop(left + direction[0] * step, top + direction[1] * step, right - left, bottom - top);
  event.preventDefault();
});

async function exportCrop(action) {
  if (cropCopy.disabled) return;
  cropBusy = cropClose.disabled = true;
  updateCropControls();
  showCropStatus(action === 'copy' ? '正在复制裁剪图…' : '正在保存裁剪图…');
  try {
    const settings = {ratio: cropRatio.value, box: cropRect, frame_sha256: cropFrame.sha256};
    const response = await window.pywebview.api.export_frame(...cropFrame.args, false, action, settings);
    showCropStatus(response.error || response.message || '已取消保存。', Boolean(response.error));
  } catch (error) {
    console.error(error);
    showCropStatus('出图失败。请检查原视频和保存位置，再试一次。', true);
  } finally {
    cropBusy = cropClose.disabled = false;
    updateCropControls();
  }
}
cropCopy.addEventListener('click', () => exportCrop('copy'));
cropSave.addEventListener('click', () => exportCrop('save'));
