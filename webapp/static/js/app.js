async function refreshTaskSidebar() {
  const container = document.getElementById('task-sidebar-list');
  if (!container) return;
  try {
    const resp = await fetch('/api/tasks');
    if (!resp.ok) return;
    const tasks = await resp.json();
    const html = (tasks || []).slice(0, 20).map(task => {
      const status = task.status || 'unknown';
      const updated = task.updated_at || task.created_at || '';
      return `
        <li class="task-list-item">
          <a href="/tasks/${task.task_id}">
            <div class="task-title">${task.task_id}</div>
            <div class="task-meta">
              <span class="badge badge-${status}">${status}</span>
              <span>${updated}</span>
            </div>
          </a>
        </li>`;
    }).join('') || '<li class="muted">暂无本地任务记录</li>';
    container.innerHTML = `<ul class="task-list">${html}</ul>`;
  } catch (err) {
    console.warn('refreshTaskSidebar failed', err);
  }
}

setInterval(refreshTaskSidebar, 20000);

async function refreshTaskDetail() {
  if (!window.SEEDANCE_TASK_ID) return;
  try {
    const resp = await fetch(`/api/tasks/${window.SEEDANCE_TASK_ID}`);
    if (!resp.ok) return;
    const data = await resp.json();
    const badge = document.getElementById('task-status-badge');
    const info = document.getElementById('task-info-json');
    if (badge) {
      const status = data.status || 'unknown';
      badge.className = `badge badge-${status}`;
      badge.textContent = status;
    }
    if (info) {
      info.textContent = JSON.stringify(data.task_info || {}, null, 2);
    }
    if (['succeeded', 'failed', 'expired', 'cancelled'].includes(data.status)) {
      setTimeout(() => window.location.reload(), 1200);
    }
  } catch (err) {
    console.warn('refreshTaskDetail failed', err);
  }
}

setInterval(refreshTaskDetail, 15000);
