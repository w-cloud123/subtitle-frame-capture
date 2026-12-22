const browseWorkspace = document.getElementById('browse-workspace');
const browseOpen = document.getElementById('browse-open');
const browsePanel = document.getElementById('browse-panel');
const browseWork = document.getElementById('browse-work');
const browseEpisode = document.getElementById('browse-episode');
const browseStatus = document.getElementById('browse-status');
const browseResults = document.getElementById('browse-results');
let browseRequest = 0;
let browseQueue = Promise.resolve();

function showBrowseStatus(message, error = false) {
  browseStatus.textContent = message;
  browseStatus.classList.toggle('error', error);
}

function updateBrowseEpisodes() {
  const previous = browseEpisode.value;
  const episodes = works.find(work => work.name === browseWork.value)?.episodes ?? [];
  browseEpisode.replaceChildren(...episodes.map(episode => new Option(`第 ${episode} 集`, episode)));
  if (episodes.includes(previous)) browseEpisode.value = previous;
  browseEpisode.disabled = !episodes.length;
  loadEpisodeBrowse();
}

function refreshBrowseLibrary() {
  if (browsePanel.hidden) return;
  const previous = browseWork.value;
  browseWork.replaceChildren(...works.map(work => new Option(work.name, work.name)));
  if (works.some(work => work.name === previous)) browseWork.value = previous;
  browseWork.disabled = !works.length;
  updateBrowseEpisodes();
}

function loadEpisodeBrowse() {
  const request = ++browseRequest;
  if (selection?.fromBrowse) closePreview();
  browseResults.replaceChildren();
  const work = browseWork.value;
  const episode = browseEpisode.value;
  if (!work || !episode) {
    showBrowseStatus('建库后可在这里浏览该集台词。');
    return;
  }
  showBrowseStatus('正在读取台词…');
  browseQueue = browseQueue.then(async () => {
    if (request !== browseRequest) return;
    try {
      const response = await window.pywebview.api.browse_episode(work, episode);
      if (request !== browseRequest) return;
      if (response.error) {
        showBrowseStatus(response.error, true);
        return;
      }
      const count = response.results.length;
      browseResults.replaceChildren(...response.results.map(
        (item, index) => renderResult(item, response.browse_id, index + 1, true),
      ));
      const occurrences = response.results.reduce((total, item) => total + item.occurrences.length, 0);
      showBrowseStatus(count ? `${count} 组 · ${occurrences} 次出现` : '该集暂无已索引的台词。');
    } catch (error) {
      console.error(error);
      if (request === browseRequest) showBrowseStatus('无法读取该集台词。请重新选择集数后再试。', true);
    }
  });
}

browseOpen.addEventListener('click', () => {
  const opening = browsePanel.hidden;
  browsePanel.hidden = !opening;
  browseWorkspace.classList.toggle('with-browser', opening);
  browseOpen.setAttribute('aria-expanded', opening);
  if (opening) refreshBrowseLibrary();
  else {
    browseRequest += 1;
    if (selection?.fromBrowse) closePreview();
  }
});
browseWork.addEventListener('change', updateBrowseEpisodes);
browseEpisode.addEventListener('change', loadEpisodeBrowse);
