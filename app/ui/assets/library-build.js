const buildOpen = document.getElementById('build-open');
const buildControls = document.getElementById('build-controls');
const buildFile = document.getElementById('build-file');
const rebuildNote = document.getElementById('rebuild-note');
const buildWork = document.getElementById('build-work');
const buildEpisode = document.getElementById('build-episode');
const buildSource = document.getElementById('build-source');
const buildSourceLabel = document.getElementById('build-source-label');
const buildAss = document.getElementById('build-ass');
const buildAssName = document.getElementById('build-ass-name');
const boxRegionPrompt = document.getElementById('box-region-prompt');
const buildContinue = document.getElementById('build-continue');
const buildCheck = document.getElementById('build-check');
const buildStart = document.getElementById('build-start');
const buildResults = document.getElementById('build-check-results');
const buildStatus = document.getElementById('build-status');
const buildProgress = document.getElementById('build-progress');
const buildCancel = document.getElementById('build-cancel');
const boxRebuild = document.getElementById('box-rebuild');
const closeBox = boxDialog.querySelector('form button');
let buildMode = false;
let buildBusy = false;
let buildReady = false;
let building = false;
let cancelRequested = false;
let buildFiles = [];
let buildIndex = 0;
let checkedRegion = null;
const emptyCheck = document.getElementById('empty-check-approval');
const emptyCheckNote = document.getElementById('empty-check-note');
emptyCheck.addEventListener('change', updateBuildButtons);
let assPath = null;
const assUpgrade = document.getElementById('ass-upgrade');
const assUpgradeNotice = document.getElementById('ass-upgrade-notice');
assUpgrade.addEventListener('change', updateBuildButtons);

function buildsAss() {
  return buildMode && buildSource.value !== 'ocr';
}

function resetBuildMode() {
  buildMode = false;
  buildControls.hidden = buildContinue.hidden = buildCheck.hidden = buildStart.hidden = buildStatus.hidden = true;
  buildResults.hidden = true;
  buildResults.replaceChildren();
  boxSave.hidden = boxRegionPrompt.hidden = false;
  boxMedia.hidden = document.getElementById('box-media-label').hidden = false;
  boxControls.classList.remove('build-mode');
  document.getElementById('subtitle-box-title').textContent = '设置字幕框';
}

function enterBuildMode(items) {
  buildMode = true;
  buildFiles = items;
  buildIndex = 0;
  buildWork.value = items[0].work || '';
  boxSave.hidden = boxRebuild.hidden = true;
  boxMedia.hidden = document.getElementById('box-media-label').hidden = true;
  boxControls.classList.add('build-mode');
  buildControls.hidden = boxControls.hidden = buildCheck.hidden = buildStart.hidden = false;
  document.getElementById('subtitle-box-title').textContent = items[0].id ? '重新建库本集' : '导入视频';
  if (!boxDialog.open) boxDialog.showModal();
  showBuildItem();
}

function invalidateBuildCheck() {
  checkedRegion = null;
  emptyCheckNote.hidden = true;
  emptyCheck.checked = false;
  buildResults.hidden = true;
  buildResults.replaceChildren();
}

function setBuildBusy(busy) {
  buildBusy = busy;
  boxSeek.disabled = boxSeconds.disabled = buildWork.disabled = buildEpisode.disabled = busy;
  buildSource.disabled = buildAss.disabled = busy || !boxFrame;
  closeBox.disabled = building;
  updateBuildButtons();
}

function updateBuildButtons() {
  const isAss = buildsAss();
  const needsUpgrade = isAss && [1, 2].includes(boxFrame?.index_version);
  assUpgradeNotice.hidden = !needsUpgrade;
  assUpgrade.disabled = buildBusy;
  const external = buildSource.value === 'external';
  boxRegionPrompt.hidden = buildCheck.hidden = isAss;
  buildAss.hidden = buildAssName.hidden = !external;
  buildAssName.textContent = external && assPath ? assPath.split(/[\\/]/).pop() : '';
  buildCheck.disabled = buildBusy || !buildReady || !boxFrame || !boxRegion || Boolean(boxAnchor);
  const sourceMissing = isAss ? external && !assPath :
    buildCheck.disabled || checkedRegion !== JSON.stringify(boxRegion);
  buildStart.disabled = (!emptyCheckNote.hidden && !emptyCheck.checked) || buildBusy || !buildReady || !boxFrame || sourceMissing || (needsUpgrade && !assUpgrade.checked);
}

function showBuildItem() {
  const item = buildFiles[buildIndex];
  buildReady = Boolean(item.id);
  boxRegion = null;
  buildEpisode.value = item.episode || '';
  buildSource.replaceChildren(new Option('硬字幕（OCR）', 'ocr'));
  buildSourceLabel.hidden = Boolean(item.id);
  assPath = null;
  assUpgrade.checked = false;
  buildEpisode.readOnly = buildWork.readOnly = Boolean(item.id);
  rebuildNote.hidden = !item.corrections;
  rebuildNote.textContent = item.corrections
    ? '本集有 ' + item.corrections + ' 处人工修正。程序会先备份索引。修正无法准确匹配时，重建将停止并保留原库。'
    : '';
  buildFile.textContent = `${buildIndex + 1}/${buildFiles.length} · ${item.path.split(/[\\/]/).pop()}`;
  boxSeconds.value = String(Math.round((item.time || 0) * 1000) / 1000);
  boxFrame = null;
  loadBuildFrame(false);
}

async function loadBuildFrame(keepRegion) {
  const seconds = boxSeconds.valueAsNumber;
  if (!Number.isFinite(seconds) || seconds < 0) {
    showBoxMessage('请输入有效的预览时间。', true);
    return;
  }
  const request = ++boxSequence;
  const item = buildFiles[buildIndex];
  const previous = boxFrame;
  const previousRegion = boxRegion;
  boxFrame = boxRegion = boxAnchor = null;
  boxWorkspace.hidden = buildContinue.hidden = true;
  invalidateBuildCheck();
  setBuildBusy(true);
  showBoxMessage(buildReady ? '正在读取视频画面…' : '正在检查文件并读取画面…');
  try {
    const result = await window.pywebview.api.build_preview(item.path, seconds, !buildReady);
    if (request !== boxSequence) return;
    if (result.error) {
      showBoxMessage(result.error, true);
      return;
    }
    boxImage.src = result.image;
    await boxImage.decode();
    if (request !== boxSequence) return;
    boxFrame = result;
    const selection = buildSource.value;
    if (!item.id) {
      const tracks = result.tracks.map(track => new Option(
        ['内嵌 ASS 轨 ' + (track.track + 1), track.language, track.title].filter(Boolean).join(' · '),
        String(track.track),
      ));
      buildSource.replaceChildren(new Option('硬字幕（OCR）', 'ocr'), ...tracks, new Option('外挂 ASS', 'external'));
      if (Array.from(buildSource.options).some(option => option.value === selection)) buildSource.value = selection;
    }
    const sameSize = previous?.size.join('x') === result.size.join('x');
    boxRegion = buildsAss() ? null : keepRegion && sameSize ? previousRegion : item.region || null;
    boxSize.textContent = `原画面 ${result.size.join(' × ')} · 全片 00:00–${timecode(result.duration)}`;
    boxWorkspace.hidden = false;
    if (result.duplicates.length) {
      const known = result.duplicates.map(hit => `${hit.work} · 第 ${hit.episode} 集`).join('、');
      showBoxMessage(`文件内容与已入库的「${known}」相同。确认后可继续。`);
      buildContinue.hidden = false;
    } else {
      buildReady = true;
      showBoxMessage('');
    }
    drawBox();
  } catch (error) {
    console.error(error);
    if (request === boxSequence) showBoxMessage('视频预览失败。请检查文件或重新选择。', true);
  } finally {
    if (request === boxSequence) setBuildBusy(false);
  }
}

buildOpen.addEventListener('click', async () => {
  buildOpen.disabled = true;
  try {
    const paths = await window.pywebview.api.choose_build_videos();
    if (paths.length) enterBuildMode(paths.map(path => ({path})));
  } catch (error) {
    console.error(error);
    showNotice('无法打开视频选择窗口。请重试。', true);
  } finally {
    buildOpen.disabled = false;
  }
});

boxRebuild.addEventListener('click', async () => {
  const request = ++boxSequence;
  const id = boxFrame.mediaId;
  boxRebuild.disabled = boxSave.disabled = boxMedia.disabled = boxSeek.disabled = true;
  try {
    const result = await window.pywebview.api.build_info(id);
    if (request !== boxSequence) return;
    if (result.error) {
      showBoxMessage(result.error, true);
      return;
    }
    enterBuildMode([{...result.item, region: result.region, corrections: result.corrections, id}]);
  } catch (error) {
    console.error(error);
    if (request === boxSequence) showBoxMessage('无法读取本集数据。请重试。', true);
  } finally {
    boxRebuild.disabled = boxMedia.disabled = false;
    if (!buildMode) {
      boxSeek.disabled = false;
      drawBox();
    }
  }
});

buildContinue.addEventListener('click', () => {
  buildReady = true;
  buildContinue.hidden = true;
  showBoxMessage('');
  updateBuildButtons();
});

buildSource.addEventListener('change', () => {
  boxRegion = boxAnchor = null;
  invalidateBuildCheck();
  if (buildReady) showBoxMessage('');
  drawBox();
});

buildAss.addEventListener('click', async () => {
  const request = boxSequence;
  setBuildBusy(true);
  try {
    const path = await window.pywebview.api.choose_build_ass();
    if (request === boxSequence && path) assPath = path;
  } catch (error) {
    console.error(error);
    if (request === boxSequence) showBoxMessage('无法选择外挂 ASS。请重试。', true);
  } finally {
    if (request === boxSequence) setBuildBusy(false);
  }
});

buildCheck.addEventListener('click', async () => {
  const request = boxSequence;
  const item = buildFiles[buildIndex];
  const {version, size, duration} = boxFrame;
  const region = boxRegion;
  invalidateBuildCheck();
  setBuildBusy(true);
  showBoxMessage('正在抽样识别字幕…');
  try {
    const result = await window.pywebview.api.build_check(item.path, version, size, region, duration, boxSeconds.valueAsNumber);
    if (request !== boxSequence) return;
    if (result.error) {
      const missing = await refreshModelRecovery();
      showBoxMessage(missing ? '缺少模型文件。请关闭此窗口并在主窗口恢复模型。' : result.error, true);
      return;
    }
    for (const sample of result.samples) {
      const card = document.createElement('figure');
      const image = document.createElement('img');
      image.src = sample.image;
      image.alt = '抽样字幕区';
      const text = document.createElement('figcaption');
      const lines = sample.lines.map(line => `${line.text}（${Math.round(line.confidence * 100)}%）`);
      text.textContent = `${timecode(sample.time)}\n${lines.join('\n') || '此处未识别到字幕'}`;
      card.append(image, text);
      buildResults.append(card);
    }
    buildResults.hidden = false;
    checkedRegion = JSON.stringify(region);
    const hasText = result.samples.some(sample => sample.lines.length);
    emptyCheckNote.hidden = hasText;
    showBoxMessage(hasText
      ? '请对照截图检查是否缺字、被遮挡、字号过小或语言不符。置信度仅供参考。'
      : '本次抽样未识别到字幕。可换到有字幕的时间，检查框选和画面，再体检。');
  } catch (error) {
    console.error(error);
    if (request === boxSequence) showBoxMessage('字幕体检失败。请检查视频和 OCR 模型后重试。', true);
  } finally {
    if (request === boxSequence) setBuildBusy(false);
  }
});

async function showBuildProgress() {
  const status = await window.pywebview.api.build_status();
  if (!building || !status.stage || cancelRequested) return;
  const {stage, done, total, can_cancel} = status;
  buildCancel.disabled = !can_cancel;
  if (total) {
    buildProgress.max = total;
    buildProgress.value = done;
  } else {
    buildProgress.removeAttribute('value');
  }
  showBoxMessage(total ? `${stage} ${done}/${total} 帧` : `${stage}…`);
}

buildStart.addEventListener('click', async () => {
  if (!buildWork.value.trim() || !buildEpisode.value.trim()) {
    showBoxMessage('请填写作品名称和集数。', true);
    return;
  }
  const item = buildFiles[buildIndex];
  const {version, size} = boxFrame;
  building = true;
  cancelRequested = false;
  buildStatus.hidden = false;
  buildCancel.disabled = false;
  buildProgress.removeAttribute('value');
  setBuildBusy(true);
  showBoxMessage('正在准备建库…');
  let polling = false;
  const progressTimer = setInterval(async () => {
    if (polling) return;
    polling = true;
    try {
      await showBuildProgress();
    } catch (error) {
      console.error(error);
    } finally {
      polling = false;
    }
  }, 450);
  let next = false;
  try {
    const choice = buildSource.value;
    const source = !buildsAss() ? null : choice === 'external' ? {path: assPath} : {track: Number(choice)};
    const result = await window.pywebview.api.build_episode(item.path, version, size, boxRegion,
      buildWork.value, buildEpisode.value, item.id ?? null, source, assUpgrade.checked);
    if (result.error) {
      const missing = await refreshModelRecovery();
      showBoxMessage(missing ? '缺少模型文件。请关闭此窗口并在主窗口恢复模型。' : result.error, true);
    } else if (result.cancelled) {
      showBoxMessage(item.id ? '已取消重建，原索引已保留。' : '当前集已取消，已完成的集数可继续检索。');
    } else {
      next = ++buildIndex < buildFiles.length;
      showBoxMessage(`第 ${buildEpisode.value} 集已建库，${result.count} 条台词。`);
      invalidateBuildCheck();
      closePreview();
      resultsPanel.hidden = true;
      await initialize();
    }
  } catch (error) {
    console.error(error);
    showBoxMessage('建库未能完成。请检查日志后重试。', true);
  } finally {
    clearInterval(progressTimer);
    buildStatus.hidden = true;
    building = false;
    setBuildBusy(false);
  }
  if (next) showBuildItem();
  else if (buildIndex === buildFiles.length) boxWorkspace.hidden = boxControls.hidden = buildControls.hidden = true;
});

buildCancel.addEventListener('click', async () => {
  buildCancel.disabled = true;
  try {
    if (await window.pywebview.api.cancel_build() && building) {
      cancelRequested = true;
      showBoxMessage('正在取消当前集…');
    }
  } catch (error) {
    console.error(error);
    buildCancel.disabled = false;
  }
});
boxDialog.addEventListener('cancel', event => { if (building) event.preventDefault(); });
window.addEventListener('pywebviewready', () => { buildOpen.disabled = false; }, {once: true});
