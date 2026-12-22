const correctionOpen = document.getElementById('correction-open');
const correctionDialog = document.getElementById('correction-dialog');
const correctionForm = document.getElementById('correction-form');
const correctionOriginal = document.getElementById('correction-original');
const correctionPosition = document.getElementById('correction-position');
const correctionText = document.getElementById('correction-text');
const correctionError = document.getElementById('correction-error');
const correctionSave = document.getElementById('correction-save');
const correctionCancel = document.getElementById('correction-cancel');

function showCorrectionError(message) {
  correctionError.textContent = message;
  correctionError.hidden = !message;
}

correctionOpen.addEventListener('click', () => {
  const occurrence = selection.occurrence;
  correctionOriginal.textContent = occurrence.raw_text;
  correctionPosition.textContent = position(occurrence, true);
  correctionText.value = occurrence.search_text;
  showCorrectionError('');
  correctionDialog.showModal();
  correctionText.focus();
  correctionText.select();
});

correctionCancel.addEventListener('click', () => correctionDialog.close());
correctionDialog.addEventListener('cancel', event => {
  if (correctionSave.disabled) event.preventDefault();
});
correctionForm.addEventListener('submit', async event => {
  event.preventDefault();
  if (correctionSave.disabled) return;
  const {searchId, rank, number, fromBrowse} = selection;
  const text = correctionText.value;
  correctionSave.disabled = correctionCancel.disabled = correctionText.disabled = true;
  showCorrectionError('');
  try {
    const response = await window.pywebview.api.correct_subtitle(searchId, rank, number, text);
    if (response.error) {
      showCorrectionError(response.error);
      return;
    }
    correctionDialog.close();
    if (response.updated) {
      closePreview();
      resultsPanel.hidden = true;
      results.replaceChildren();
      refreshBrowseLibrary();
      showNotice('修正已保存。可以用修正后的文字搜索这句台词。');
      if (fromBrowse && !browsePanel.hidden) browseEpisode.focus();
      else queryInput.focus();
    }
  } catch (error) {
    console.error(error);
    showCorrectionError('未能连接索引服务。请重试。');
  } finally {
    correctionSave.disabled = correctionCancel.disabled = correctionText.disabled = false;
    if (correctionDialog.open) correctionText.focus();
  }
});
