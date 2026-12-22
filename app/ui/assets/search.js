const welcome = document.getElementById('welcome');
const searchWorkspace = document.getElementById('search-workspace');
document.getElementById('welcome-import').addEventListener('click', () => document.getElementById('build-open').click());

const form = document.getElementById('search-form');
const queryInput = document.getElementById('query');
const workFilter = document.getElementById('work');
const episodeFilter = document.getElementById('episode');
const submit = document.getElementById('submit-search');
const libraryState = document.getElementById('library-state');
const notice = document.getElementById('notice');
const resultsPanel = document.getElementById('results-panel');
const resultsSummary = document.getElementById('results-summary');
const results = document.getElementById('results');
let works = [];
let searchPending = false;

function showNotice(message, error = false) {
  notice.textContent = message;
  notice.classList.toggle('error', error);
  notice.hidden = !message;
}

function setOptions(select, label, values) {
  select.replaceChildren(new Option(label, ''), ...values.map(([value, text]) => new Option(text, value)));
}

function updateEpisodes() {
  const selected = episodeFilter.value;
  const eligibleWorks = workFilter.value ? works.filter(work => work.name === workFilter.value) : works;
  const episodes = [...new Set(eligibleWorks.flatMap(work => work.episodes))]
    .sort((left, right) => left.localeCompare(right, 'zh-CN', { numeric: true }));
  setOptions(episodeFilter, '全部集数', episodes.map(episode => [episode, `第 ${episode} 集`]));
  episodeFilter.value = episodes.includes(selected) ? selected : '';
}

function timecode(seconds) {
  const milliseconds = Math.round(seconds * 1000);
  const whole = Math.floor(milliseconds / 1000);
  const two = value => String(value).padStart(2, '0');
  const minutes = two(Math.floor(whole / 60) % 60);
  const fraction = String(milliseconds % 1000).padStart(3, '0');
  const time = `${minutes}:${two(whole % 60)}.${fraction}`;
  return whole >= 3600 ? `${two(Math.floor(whole / 3600))}:${time}` : time;
}

function position(occurrence, showEnd = false) {
  const start = timecode(occurrence.start);
  const end = timecode(occurrence.end);
  const time = showEnd && start !== end ? `${start}–${end}` : start;
  return `${occurrence.work} · 第 ${occurrence.episode} 集 · ${time}`;
}

function renderPosition(occurrence, searchId, rank, number, showEnd = false, timeOnly = false) {
  const row = document.createElement(showEnd ? 'li' : 'div');
  row.className = 'position-row';
  const text = document.createElement('span');
  text.className = 'position';
  const start = timecode(occurrence.start);
  const end = timecode(occurrence.end);
  text.textContent = timeOnly ? (showEnd && start !== end ? `${start}–${end}` : start) : position(occurrence, showEnd);
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'preview-action';
  button.textContent = '预览截图';
  button.setAttribute('aria-label', `预览截图 ${position(occurrence, showEnd)}`);
  button.setAttribute('aria-pressed', 'false');
  row.classList.add('selectable-position');
  button.addEventListener('click', () => openPreview({occurrence, searchId, rank, number, button, fromBrowse: timeOnly}));
  row.append(text, button);
  return row;
}

function renderResult(item, searchId, rank, timeOnly = false) {
  const card = document.createElement('li');
  card.className = 'result';
  const first = item.occurrences[0];
  const heading = document.createElement('h3');
  heading.textContent = first.search_text;
  heading.dir = 'auto';
  card.append(heading);
  if (item.occurrences.length === 1) {
    card.append(renderPosition(first, searchId, rank, 1, false, timeOnly));
    return card;
  }
  const details = document.createElement('details');
  const summary = document.createElement('summary');
  summary.textContent = `${item.occurrences.length} 次出现`;
  const list = document.createElement('ul');
  list.className = 'occurrences';
  item.occurrences.forEach((occurrence, index) => list.append(
    renderPosition(occurrence, searchId, rank, index + 1, true, timeOnly),
  ));
  details.append(summary, list);
  card.append(renderPosition(first, searchId, rank, 1, false, timeOnly), details);
  return card;
}

async function initialize() {
  works = [];
  try {
    const response = await window.pywebview.api.library();
    if (response.error && !response.empty) {
      libraryState.textContent = '索引不可用';
      showNotice(response.error, true);
      return;
    }
    works = response.works || [];
    welcome.hidden = Boolean(works.length);
    searchWorkspace.hidden = !works.length;
    document.body.classList.toggle('empty-library', !works.length);
    if (!works.length) {
      libraryState.textContent = '暂无台词';
      libraryState.classList.remove('ready');
      document.getElementById('subtitle-box-open').disabled = true;
      submit.disabled = true;
      showNotice('');
      return;
    }
    document.getElementById('subtitle-box-open').disabled = false;
    showNotice('');
    setOptions(workFilter, '全部作品', works.map(work => [work.name, work.name]));
    updateEpisodes();
    const totalEpisodes = works.reduce((total, work) => total + work.episodes.length, 0);
    libraryState.textContent = `已收录 ${works.length} 部作品 · ${totalEpisodes} 集`;
    libraryState.classList.add('ready');
    workFilter.disabled = false;
    episodeFilter.disabled = false;
    submit.disabled = false;
    if (!document.querySelector('dialog[open]')) queryInput.focus();
  } catch (error) {
    console.error(error);
    libraryState.textContent = '索引读取失败';
    showNotice('无法连接检索服务。请关闭窗口后重新打开。', true);
  } finally {
    refreshBrowseLibrary();
  }
}

workFilter.addEventListener('change', updateEpisodes);
form.addEventListener('submit', async event => {
  event.preventDefault();
  if (submit.disabled || historyClearing) return;
  const query = queryInput.value.trim();
  const work = workFilter.value || null;
  const episode = episodeFilter.value || null;
  if (!query) {
    showNotice('请输入记得的台词或你想表达的意思。', true);
    return;
  }
  searchPending = submit.disabled = true;
  submit.textContent = '搜索中…';
  resultsPanel.hidden = true;
  if (!browsePanel.hidden) browseOpen.click();
  closePreview();
  showNotice('正在搜索台词…');
  try {
    const response = await window.pywebview.api.search(query, work, episode);
    if (response.error) {
      await refreshModelRecovery();
      showNotice(response.error, true);
      return;
    }
    if (!response.results.length) {
      const message = '这个范围内没有返回候选台词。试试扩大搜索范围或换一种说法。';
      showNotice(response.history_error ? `${message} ${response.history_error}` : message, !!response.history_error);
      return;
    }
    const scope = [work || '全部作品', episode ? `第 ${episode} 集` : '全部集数'];
    results.replaceChildren(...response.results.map((item, index) => renderResult(item, response.search_id, index + 1)));
    resultsSummary.textContent = `${scope.join(' · ')} · ${response.results.length} 条候选`;
    resultsPanel.hidden = false;
    document.body.classList.add('working');
    showNotice(response.history_error || '', !!response.history_error);
  } catch (error) {
    console.error(error);
    showNotice('无法连接检索服务。请关闭窗口后重新打开。', true);
  } finally {
    submit.textContent = '搜索';
    searchPending = submit.disabled = false;
    await refreshSearchHistory();
  }
});

window.addEventListener('pywebviewready', initialize, { once: true });
