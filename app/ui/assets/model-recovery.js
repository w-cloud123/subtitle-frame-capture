const recoveryPanel = document.getElementById('model-recovery');
const recoveryMessage = document.getElementById('model-recovery-message');
const recoveryDownload = document.getElementById('model-recovery-download');
const recoveryManual = document.getElementById('model-recovery-manual');

async function refreshModelRecovery() {
  const status = await window.pywebview.api.model_status();
  if (!status.missing) {
    recoveryPanel.hidden = true;
    return false;
  }
  recoveryPanel.hidden = false;
  recoveryManual.hidden = false;
  recoveryDownload.hidden = !status.download_available;
  recoveryMessage.textContent = `缺少 ${status.missing} 份模型文件。请先恢复，再建库或检索。`;
  return true;
}

recoveryDownload.addEventListener('click', async () => {
  recoveryDownload.disabled = true;
  recoveryMessage.textContent = '正在下载并校验模型…';
  try {
    const result = await window.pywebview.api.download_models();
    if (result.error) {
      recoveryMessage.textContent = result.error;
      recoveryDownload.textContent = '重试下载';
      return;
    }
    recoveryMessage.textContent = '模型已恢复。可以重新尝试建库或检索。';
    recoveryDownload.hidden = true;
    recoveryManual.hidden = true;
  } catch (error) {
    console.error(error);
    recoveryMessage.textContent = '无法连接模型恢复服务。请重试或按离线说明恢复。';
    recoveryDownload.textContent = '重试下载';
  } finally {
    recoveryDownload.disabled = false;
  }
});

window.addEventListener('pywebviewready', () => {
  refreshModelRecovery().catch(console.error);
}, {once: true});
