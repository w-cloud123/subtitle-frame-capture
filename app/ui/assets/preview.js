const previewWorkspace = document.getElementById('result-workspace');
const previewPanel = document.getElementById('preview-panel');
const previewQuote = document.getElementById('preview-quote');
const previewSource = document.getElementById('preview-source');
const previewCrop = document.getElementById('preview-crop');
const previewMessage = document.getElementById('preview-message');
const previewFontNote = document.getElementById('preview-font-note');
const previewFigure = document.getElementById('preview-figure');
const previewImage = document.getElementById('preview-image');
const previewTime = document.getElementById('preview-time');
const previewChoices = document.getElementById('preview-choices');
const framePrevious = document.getElementById('frame-previous');
const frameNext = document.getElementById('frame-next');
const frameReview = document.getElementById('frame-review');
const frameExport = document.getElementById('frame-export');
const manualCropOpen = document.getElementById('manual-crop-open');
const frameCopy = document.getElementById('frame-copy');
const frameSave = document.getElementById('frame-save');
const relinkPanel = document.getElementById('relink-panel');
const relinkChoose = document.getElementById('relink-choose');
const relinkFigure = document.getElementById('relink-figure');
const relinkImage = document.getElementById('relink-image');
const relinkSource = document.getElementById('relink-source');
const relinkConfirm = document.getElementById('relink-confirm');
const relinkCancel = document.getElementById('relink-cancel');
let relinkToken = null;
let exportPending = false;
const reviewLabels = {
  same: '字幕一致',
  uncertain: '请目视确认。OCR 读到的字幕与原台词接近。',
  changed: '字幕可能已变化或消失。请查看画面。',
  ass_visible: '当前帧在所选字幕的显示时段内。',
  ass_outside: '当前帧已离开所选字幕的显示时段。',
  missing_region: '请先为该视频保存字幕框，再复核字幕。',
  changed_size: '画面尺寸已变化。请重新设置字幕框，再复核字幕。',
  error: '字幕复核失败。请检查 OCR 模型和索引，再试一次。',
};
let selection = null;
let sequence = 0;
let activeImage = 0;
let currentTime = null;
let currentFrameDigest = null;
const frameSize = document.getElementById('frame-size');

function showFrameSize(size) {
  frameSize.hidden = !size;
  frameSize.textContent = size ? `${size.join(' × ')} · PNG` : '';
}
let movedFrame = null;
let galleryCrop = true;

function showFrameReview(status) {
  frameReview.textContent = status ? reviewLabels[status] : '';
  frameReview.hidden = !status;
  frameReview.classList.toggle('same', status === 'same');
}

function setFrameBusy(busy) {
  previewCrop.disabled = busy;
  framePrevious.disabled = busy;
  frameNext.disabled = busy;
  manualCropOpen.disabled = frameCopy.disabled = frameSave.disabled = busy || exportPending || currentTime === null;
}

function clearRelinkPreview() {
  relinkToken = null;
  relinkFigure.hidden = true;
  relinkImage.removeAttribute('src');
}

function setRelinkBusy(busy) {
  relinkChoose.disabled = relinkConfirm.disabled = relinkCancel.disabled = busy;
}

function resetPreviewImages() {
  clearRelinkPreview();
  setRelinkBusy(false);
  relinkPanel.hidden = true;
  frameExport.hidden = true;
  previewFigure.hidden = true;
  previewImage.removeAttribute('src');
  currentTime = null;
  currentFrameDigest = null;
  showFrameSize(null);
  movedFrame = null;
  showFrameReview(null);
  previewChoices.hidden = true;
  previewChoices.replaceChildren();
}

function closePreview() {
  sequence += 1;
  selection?.button.setAttribute('aria-pressed', 'false');
  selection = null;
  previewPanel.hidden = true;
  previewWorkspace.classList.remove('with-preview');
  resetPreviewImages();
}

function openPreview(hit) {
  selection?.button.setAttribute('aria-pressed', 'false');
  selection = hit;
  hit.button.setAttribute('aria-pressed', 'true');
  activeImage = 0;
  previewQuote.textContent = hit.occurrence.search_text;
  previewQuote.dir = 'auto';
  document.body.classList.add('working');
  document.getElementById('correction-open').hidden = hit.occurrence.source_type !== 'hard_subtitle';
  previewSource.textContent = position(hit.occurrence, true);
  previewFontNote.hidden = hit.occurrence.source_type !== 'soft_subtitle';
  previewPanel.hidden = false;
  previewWorkspace.classList.add('with-preview');
  previewPanel.focus({preventScroll: true});
  previewPanel.scrollIntoView({block: 'nearest'});
  requestPreview();
}

function showPreviewMessage(message, error = false) {
  previewMessage.textContent = message;
  previewMessage.classList.toggle('error', error);
  previewMessage.hidden = !message;
}

function showPreviewFailure(result) {
  if (result.can_relink) {
    resetPreviewImages();
    relinkPanel.hidden = false;
  }
  showPreviewMessage(result.error, true);
}

async function chooseRelinkVideo() {
  const request = ++sequence;
  const {searchId, rank, number} = selection;
  clearRelinkPreview();
  setRelinkBusy(true);
  showPreviewMessage('正在读取所选视频的画面…');
  try {
    const result = await window.pywebview.api.choose_relink_video(searchId, rank, number);
    if (request !== sequence) return;
    if (result.cancelled) {
      showPreviewMessage('已取消选择。可以重新定位原视频。');
    } else if (result.error) {
      showPreviewMessage(result.error, true);
    } else {
      relinkToken = result.token;
      relinkImage.src = result.image;
      relinkSource.textContent = result.path + ' · ' + timecode(result.time);
      relinkFigure.hidden = false;
      showPreviewMessage('');
    }
  } catch (error) {
    console.error(error);
    if (request === sequence) showPreviewMessage('无法预览所选视频。请重新选择文件。', true);
  } finally {
    if (request === sequence) setRelinkBusy(false);
  }
}

async function confirmRelinkVideo() {
  if (relinkToken === null) return;
  const request = ++sequence;
  const {searchId, rank, number} = selection;
  setRelinkBusy(true);
  showPreviewMessage('正在更新原视频路径…');
  try {
    const result = await window.pywebview.api.confirm_relink_video(searchId, rank, number, relinkToken);
    if (request !== sequence) return;
    if (result.error) {
      clearRelinkPreview();
      showPreviewMessage(result.error, true);
      return;
    }
    await requestPreview();
  } catch (error) {
    console.error(error);
    if (request === sequence) showPreviewMessage('无法更新原视频路径。请重新打开候选画面后重试。', true);
  } finally {
    if (request === sequence) setRelinkBusy(false);
  }
}

function displayCandidates(candidates) {
  galleryCrop = previewCrop.checked;
  const buttons = [];
  function choose(index) {
    activeImage = index;
    const candidate = candidates[index];
    movedFrame = null;
    currentTime = candidate.time;
    currentFrameDigest = candidate.frame_sha256;
    showFrameSize(candidate.size);
    previewImage.src = candidate.image;
    previewTime.textContent = timecode(candidate.time);
    showFrameReview(null);
    buttons.forEach((button, number) => button.setAttribute('aria-pressed', String(number === index)));
  }
  candidates.forEach((candidate, index) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'frame-choice';
    const thumbnail = document.createElement('img');
    thumbnail.alt = '';
    thumbnail.src = candidate.image;
    const label = document.createElement('span');
    label.textContent = timecode(candidate.time);
    button.append(thumbnail, label);
    button.addEventListener('click', () => {
      sequence += 1;
      activeImage = index;
      if (galleryCrop !== previewCrop.checked) {
        requestPreview();
        return;
      }
      setFrameBusy(false);
      showPreviewMessage('');
      choose(index);
    });
    buttons.push(button);
  });
  previewChoices.replaceChildren(...buttons);
  choose(Math.min(activeImage, candidates.length - 1));
  frameExport.hidden = false;
  previewFigure.hidden = false;
  previewChoices.hidden = candidates.length < 2;
}

async function requestPreview() {
  const request = ++sequence;
  const {searchId, rank, number} = selection;
  setFrameBusy(true);
  resetPreviewImages();
  showPreviewMessage('正在生成候选画面…');
  try {
    const response = await window.pywebview.api.preview(searchId, rank, number, previewCrop.checked);
    if (request !== sequence) return;
    if (response.error) {
      showPreviewFailure(response);
      return;
    }
    displayCandidates(response.candidates);
    showPreviewMessage('');
  } catch (error) {
    console.error(error);
    if (request === sequence) showPreviewMessage('预览未能完成。请重新选择台词位置后再试。', true);
  } finally {
    if (request === sequence) setFrameBusy(false);
  }
}

function showMovedFrame() {
  showFrameSize(previewCrop.checked ? movedFrame.cropped_size : movedFrame.size);
  previewImage.src = (previewCrop.checked && movedFrame.cropped) || movedFrame.full;
  previewTime.textContent = timecode(movedFrame.time);
}

async function stepFrame(direction) {
  if (currentTime === null) return;
  const request = ++sequence;
  const {searchId, rank, number} = selection;
  setFrameBusy(true);
  showPreviewMessage('正在移帧并复核字幕…');
  try {
    const result = await window.pywebview.api.step_frame(searchId, rank, number, currentTime, direction);
    if (request !== sequence) return;
    if (result.error) {
      showPreviewFailure(result);
      return;
    }
    if (result.boundary) {
      showPreviewMessage(result.boundary);
      return;
    }
    movedFrame = result.frame;
    currentTime = movedFrame.time;
    currentFrameDigest = movedFrame.frame_sha256;
    showMovedFrame();
    previewChoices.querySelectorAll('button').forEach(button => button.setAttribute('aria-pressed', 'false'));
    showPreviewMessage('');
    showFrameReview(result.review);
  } catch (error) {
    console.error(error);
    if (request === sequence) showPreviewMessage('无法移动到相邻帧。请重新选择候选画面后再试。', true);
  } finally {
    if (request === sequence) setFrameBusy(false);
  }
}

document.getElementById('preview-close').addEventListener('click', () => {
  const button = selection.button;
  closePreview();
  button.focus();
});
relinkChoose.addEventListener('click', chooseRelinkVideo);
relinkConfirm.addEventListener('click', confirmRelinkVideo);
relinkCancel.addEventListener('click', () => {
  clearRelinkPreview();
  showPreviewMessage('已取消重新定位。可以重新选择原视频。');
  relinkChoose.focus();
});
previewCrop.addEventListener('change', () => {
  if (movedFrame) {
    sequence += 1;
    showPreviewMessage('');
    showMovedFrame();
  }
  else requestPreview();
});
previewPanel.addEventListener('keydown', event => {
  if (event.isComposing || event.target.matches('input, select, textarea') || !selection) return;
  if (event.key === 'Escape') {
    document.getElementById('preview-close').click();
  } else if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
    const control = event.key === 'ArrowLeft' ? framePrevious : frameNext;
    if (!control.disabled && currentTime !== null) control.click();
  } else return;
  event.preventDefault();
});
framePrevious.addEventListener('click', () => stepFrame(-1));
frameNext.addEventListener('click', () => stepFrame(1));

async function exportFrame(action) {
  if (currentTime === null || exportPending) return;
  const request = sequence;
  const {searchId, rank, number} = selection;
  exportPending = true;
  manualCropOpen.disabled = frameCopy.disabled = frameSave.disabled = true;
  showPreviewMessage(action === 'copy' ? '正在复制图片…' : '正在保存原图…');
  try {
    const result = await window.pywebview.api.export_frame(searchId, rank, number, currentTime, previewCrop.checked, action, null, currentFrameDigest);
    if (request !== sequence) return;
    if (result.error) showPreviewFailure(result);
    else showPreviewMessage(result.message || '');
  } catch (error) {
    console.error(error);
    if (request === sequence) showPreviewMessage('出图失败。请重新选择画面并重试。', true);
  } finally {
    exportPending = false;
    manualCropOpen.disabled = frameCopy.disabled = frameSave.disabled = frameNext.disabled || currentTime === null;
  }
}
frameCopy.addEventListener('click', () => exportFrame('copy'));
frameSave.addEventListener('click', () => exportFrame('save'));
