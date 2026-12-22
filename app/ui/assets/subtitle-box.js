const boxDialog = document.getElementById('subtitle-box-dialog');
const boxOpen = document.getElementById('subtitle-box-open');
const boxControls = document.getElementById('box-controls');
const boxMedia = document.getElementById('box-media');
const boxSeconds = document.getElementById('box-seconds');
const boxSeek = document.getElementById('box-seek');
const boxWorkspace = document.getElementById('box-workspace');
const boxSurface = document.getElementById('box-surface');
const boxImage = document.getElementById('box-image');
const boxOverlay = document.getElementById('box-overlay');
const boxSave = document.getElementById('box-save');
const boxMessage = document.getElementById('box-message');
const boxSize = document.getElementById('box-current-size');
let boxFiles = [];
let boxFrame = null;
let boxRegion = null;
let boxAnchor = null;
let boxSequence = 0;

function showBoxMessage(message, error = false) {
  boxMessage.textContent = message;
  boxMessage.classList.toggle('error', error);
  boxMessage.hidden = !message;
}

function drawBox() {
  boxOverlay.hidden = !boxRegion;
  boxSave.disabled = !boxRegion || !!boxAnchor;
  if (buildMode) updateBuildButtons();
  if (!boxRegion) return;
  const [left, top, right, bottom] = boxRegion;
  Object.assign(boxOverlay.style, {
    left: `${left * 100}%`, top: `${top * 100}%`,
    width: `${(right - left) * 100}%`, height: `${(bottom - top) * 100}%`,
  });
}

async function loadBoxFrame(keepRegion) {
  const seconds = boxSeconds.valueAsNumber;
  if (!Number.isFinite(seconds) || seconds < 0) {
    showBoxMessage('请输入大于或等于 0 的时间。', true);
    return;
  }
  if (buildMode) return loadBuildFrame(keepRegion);
  const request = ++boxSequence;
  const mediaId = Number(boxMedia.value);
  const previous = boxFrame;
  const previousRegion = boxRegion;
  boxFrame = null;
  boxRebuild.hidden = true;
  boxAnchor = null;
  boxWorkspace.hidden = true;
  boxSave.disabled = true;
  boxSeek.disabled = true;
  showBoxMessage('正在读取视频画面…');
  try {
    const response = await window.pywebview.api.subtitle_frame(mediaId, seconds);
    if (request !== boxSequence) return;
    if (response.error) {
      showBoxMessage(response.error, true);
      return;
    }
    boxImage.src = response.image;
    await boxImage.decode();
    if (request !== boxSequence) return;
    boxFrame = {mediaId, size: response.size};
    const sameSize = previous?.size.join('x') === response.size.join('x');
    boxRegion = keepRegion && previous?.mediaId === mediaId && sameSize ? previousRegion : response.region;
    boxSize.textContent = `原画面 ${response.size.join(' × ')}`;
    boxWorkspace.hidden = false;
    boxRebuild.hidden = false;
    drawBox();
    showBoxMessage(response.size_changed ? '画面尺寸已变化。请重新框选字幕区。' : '');
  } catch (error) {
    console.error(error);
    if (request === boxSequence) showBoxMessage('预览未能显示。请重新选择视频后重试。', true);
  } finally {
    if (request === boxSequence) boxSeek.disabled = false;
  }
}

function selectBoxVideo() {
  const video = boxFiles.find(item => String(item.id) === boxMedia.value);
  boxSeconds.value = String(Math.round(video.time * 1000) / 1000);
  loadBoxFrame(false);
}

boxOpen.addEventListener('click', async () => {
  resetBuildMode();
  const request = ++boxSequence;
  boxControls.hidden = true;
  boxWorkspace.hidden = true;
  boxDialog.showModal();
  showBoxMessage('正在读取视频列表…');
  try {
    const response = await window.pywebview.api.subtitle_media();
    if (request !== boxSequence) return;
    if (response.error || !response.files.length) {
      showBoxMessage(response.error || '暂无已建库的视频。请先为视频建库。', Boolean(response.error));
      return;
    }
    boxFiles = response.files;
    boxMedia.replaceChildren(...boxFiles.map(item => {
      const name = item.path.split(/[\\/]/).pop();
      return new Option(`${item.work} · 第 ${item.episode} 集 · ${name}`, item.id);
    }));
    boxControls.hidden = false;
    selectBoxVideo();
  } catch (error) {
    console.error(error);
    if (request === boxSequence) showBoxMessage('无法读取视频列表。请关闭窗口后重新打开。', true);
  }
});

function boxPoint(event) {
  const frame = boxImage.getBoundingClientRect();
  const clamp = value => Math.max(0, Math.min(value, 1));
  return [clamp((event.clientX - frame.left) / frame.width), clamp((event.clientY - frame.top) / frame.height)];
}

function moveBox(event) {
  if (!boxAnchor) return;
  const [x, y] = boxPoint(event);
  const [startX, startY] = boxAnchor;
  boxRegion = x !== startX && y !== startY ? [
    Math.min(startX, x), Math.min(startY, y), Math.max(startX, x), Math.max(startY, y),
  ] : null;
  drawBox();
}

boxSurface.addEventListener('keydown', event => {
  const deltas = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]};
  const delta = deltas[event.key];
  if (!delta || !boxFrame || boxAnchor || (buildMode ? buildBusy : boxMedia.disabled) || buildsAss()) return;
  event.preventDefault();
  const [left, top, right, bottom] = boxRegion || [0.1, 0.67, 0.9, 0.93];
  const limit = (value, min, max) => Math.max(min, Math.min(max, value));
  const stepX = delta[0] * 0.01;
  const stepY = delta[1] * 0.01;
  if (event.shiftKey) {
    boxRegion = [left, top, limit(right + stepX, left + 0.02, 1), limit(bottom + stepY, top + 0.02, 1)];
  } else {
    const dx = limit(stepX, -left, 1 - right);
    const dy = limit(stepY, -top, 1 - bottom);
    boxRegion = [left + dx, top + dy, right + dx, bottom + dy];
  }
  if (buildMode) invalidateBuildCheck();
  drawBox();
});
boxSurface.addEventListener('pointerdown', event => {
  if (buildsAss()) return;
  if (!boxFrame || event.button !== 0 || (buildMode ? buildBusy : boxMedia.disabled)) return;
  if (buildMode) invalidateBuildCheck();
  boxAnchor = boxPoint(event);
  boxSurface.setPointerCapture(event.pointerId);
  boxRegion = null;
  showBoxMessage('');
  drawBox();
});
boxSurface.addEventListener('pointermove', moveBox);
boxSurface.addEventListener('pointerup', event => {
  if (!boxAnchor) return;
  moveBox(event);
  boxAnchor = null;
  drawBox();
});
boxSurface.addEventListener('pointercancel', () => {
  boxAnchor = null;
  boxRegion = null;
  drawBox();
});
boxMedia.addEventListener('change', selectBoxVideo);
boxSeek.addEventListener('click', () => loadBoxFrame(true));
boxDialog.addEventListener('close', () => { boxSequence += 1; resetBuildMode(); });

boxSave.addEventListener('click', async () => {
  const request = boxSequence;
  boxSave.disabled = boxSeek.disabled = boxMedia.disabled = boxRebuild.disabled = true;
  showBoxMessage('正在保存字幕框…');
  try {
    const response = await window.pywebview.api.save_subtitle_box(boxFrame.mediaId, boxRegion);
    if (request !== boxSequence) return;
    if (response.error) {
      showBoxMessage(response.error, true);
      return;
    }
    showBoxMessage(response.changed ? '字幕框已更新。请点击「重新建库本集」重新提取字幕。' : '字幕框已保存。');
  } catch (error) {
    console.error(error);
    if (request === boxSequence) showBoxMessage('字幕框未能保存。请检查索引后重试。', true);
  } finally {
    boxMedia.disabled = boxRebuild.disabled = false;
    if (request === boxSequence) {
      boxSeek.disabled = false;
      drawBox();
    }
  }
});

window.addEventListener('pywebviewready', () => { boxOpen.disabled = false; }, {once: true});
