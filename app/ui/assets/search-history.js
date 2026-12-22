const historyPanel = document.getElementById('search-history');
const historyList = document.getElementById('history-list');
const historyState = document.getElementById('history-state');
const historyClear = document.getElementById('history-clear');
let historyClearing = false;
let historyRequest = 0;

function historyMessage(message) {
  historyState.textContent = message;
  historyState.hidden = !message;
}

function replaySearch(entry) {
  if (submit.disabled || historyClearing) return;
  const scope = entry.work === null ? works : works.filter(item => item.name === entry.work);
  if (!scope.length || (entry.episode !== null && !scope.some(item => item.episodes.includes(entry.episode)))) {
    historyMessage('当时的作品或集数不在当前索引中。请选择范围后手动搜索。');
    return;
  }
  queryInput.value = entry.query;
  workFilter.value = entry.work ?? '';
  updateEpisodes();
  episodeFilter.value = entry.episode ?? '';
  form.requestSubmit();
}

function renderHistory(entries) {
  historyList.replaceChildren();
  entries.forEach(entry => {
    const item = document.createElement('li');
    const action = document.createElement('button');
    action.type = 'button';
    action.className = 'history-entry';
    const query = document.createElement('span');
    query.textContent = entry.query;
    const scope = document.createElement('span');
    scope.className = 'position';
    const episode = entry.episode === null ? '全部集数' : `第 ${entry.episode} 集`;
    scope.textContent = `${entry.work ?? '全部作品'} · ${episode}`;
    action.append(query, scope);
    action.addEventListener('click', () => replaySearch(entry));
    item.append(action);
    historyList.append(item);
  });
  historyClear.hidden = !entries.length;
  historyMessage(entries.length ? '' : '暂无搜索历史。');
}

async function refreshSearchHistory() {
  if (!historyPanel.open || historyClearing || searchPending) return;
  const request = ++historyRequest;
  try {
    const result = await window.pywebview.api.search_history();
    if (request !== historyRequest) return;
    if (result.error) {
      historyList.replaceChildren();
      historyClear.hidden = false;
      historyMessage(result.error);
      return;
    }
    renderHistory(result.entries);
  } catch (error) {
    console.error(error);
    if (request === historyRequest) historyMessage('无法读取搜索历史。请重试。');
  }
}

historyPanel.addEventListener('toggle', refreshSearchHistory);
historyClear.addEventListener('click', async () => {
  if (historyClearing || searchPending) return;
  historyRequest += 1;
  historyClearing = historyClear.disabled = true;
  try {
    const result = await window.pywebview.api.clear_search_history();
    if (result.error) {
      historyMessage(result.error);
      return;
    }
    renderHistory([]);
    document.getElementById('history-toggle').focus();
  } catch (error) {
    console.error(error);
    historyMessage('无法清空搜索历史。请重试。');
  } finally {
    historyClearing = historyClear.disabled = false;
  }
});
