'use strict';

// Static glyphs from the approved offline workspace.
const paths = {
  copy:'M9 8h11v13H9zM5 16H3V3h11v2',
  refresh:'M20 6v5h-5m5 0a8 8 0 1 0-2 7',
  power:'M12 2v10M6 5a9 9 0 1 0 12 0',
  grip:'M9 5h.3M15 5h.3M9 12h.3M15 12h.3M9 19h.3M15 19h.3',
  expand:'M4 10V4h6m4 0h6v6m0 4v6h-6m-4 0H4v-6',
  shrink:'M10 4v6H4m16 0h-6V4m0 16v-6h6M4 14h6v6',
  reset:'M4 10a8 8 0 1 1 1 7M4 4v6h6',
  back:'M20 12H4l6-6m-6 6 6 6',
  tree:'M12 20v-6m0 0L5 9V5m7 9 7-5V5m-7 9V6M3 4a2 2 0 1 0 4 0 2 2 0 1 0-4 0M17 4a2 2 0 1 0 4 0 2 2 0 1 0-4 0M10 5a2 2 0 1 0 4 0 2 2 0 1 0-4 0M10 20a2 2 0 1 0 4 0 2 2 0 1 0-4 0',
  layers:'M2 7l10-5 10 5-10 5L2 7m0 5 10 5 10-5M2 17l10 5 10-5',
  grid:'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  list:'M8 5h13M8 12h13M8 19h13M3 5h.2M3 12h.2M3 19h.2',
  bot:'M9 3h3v4M5 7h14q2 0 2 2v9q0 2-2 2H5q-2 0-2-2V9q0-2 2-2M8 12v3m8-3v3M1 12v3m22-3v3',
  pulse:'M2 12h4l4-9 4 18 4-9h4',
  shield:'M12 2l8.5 3.5V12q-.5 6-8.5 10-8-4-8.5-10V5.5zM8 12l3 3 5-6',
  clock:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 6v6l4 2',
  branch:'M3 9h6v6H3zM15 2h6v6h-6zM15 16h6v6h-6zM9 12h3m0 0V6q0-1 1-1h2m-3 7v6q0 1 1 1h2',
  arrow:'M4 12h16m-6-6 6 6-6 6', right:'M9 6l6 6-6 6', down:'M6 9l6 6 6-6',
  help:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9 9a3 3 0 1 1 4 3q-1 .4-1 2m0 3v.2',
  search:'M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0M16 16l5 5',
  'claude-code':'M12 2v20M2 12h20M5 5l14 14M5 19 19 5M8 3l8 18M3 16l18-8M3 8l18 8M8 21l8-18',
  codex:'M12 2 21 7v10l-9 5-9-5V7zM8 9l3 3-3 3m5 0h3',
  'gemini-cli':'M12 1C13.5 8 16 10.5 23 12 16 13.5 13.5 16 12 23 10.5 16 8 13.5 1 12 8 10.5 10.5 8 12 1Z'
};

function inspect(frame, id) {
  const run = frame.runs.find(item => item.id === id);
  if (!run || frame.status !== 'current') return null;
  return {run, tasks: frame.tasks.filter(t => ownerOf(t) === id), retired: false};
}

// Only a complete observation can retire a selection. Keep the last confirmed rows
// even when the remaining project drops back to one or zero open sessions.
function observe(previous, frame) {
  const old = previous.pin;
  let pin = old;
  if (old && frame.status === 'current') {
    const next = inspect(frame, old.run.id);
    pin = next && next.run.key === old.run.key ? next : {...old, retired:true};
  }
  return {frame, pin, multiple: frame.runs.length > 1};
}

function icon(name) {
  return `<svg aria-hidden="true" viewBox="0 0 24 24" fill="${name === 'gemini-cli' ? 'currentColor' : 'none'}"
    stroke="currentColor" stroke-width="${name === 'grip' ? 3 : 1.7}" stroke-linecap="round"
    stroke-linejoin="round"><path d="${paths[name]}"/></svg>`;
}

function esc(value) {
  return String(value).replace(/[&"<>']/g, char => ({
    '&': '&amp;', '"': '&quot;', '<': '&lt;', '>': '&gt;', "'": '&#39;'
  })[char]);
}

const $ = selector => document.querySelector(selector);
const $$ = selector => [...document.querySelectorAll(selector)];
const providers = new Map([['codex', 'Codex'], ['claude-code', 'Claude Code'], ['gemini-cli', 'Gemini CLI']]);
const phases = {
  implement:'В работе', validate:'Проверка', 'validation-blocked':'Проверка остановлена',
  blocked:'Блокировка', paused:'На паузе', waiting:'Ожидание', 'awaiting-validation':'Ждёт проверки',
  plan:'Планирование', review:'Ревью', 'deferred-processing':'Подведение итогов',
  'refresh-profile':'Обновление профиля', unknown:'Этап неизвестен'
};
const names = {overview:'Обзор проекта', queue:'Очередь задач', agents:'Агенты', events:'События', history:'История'};
const noTeam = ['bot', 'Нет данных об агентах', 'В снимке нет подтверждённых команд. Для команд директора нужны параметры --director и --run.'];
const provider = run => providers.get(run.provider) || run.provider || 'Провайдер неизвестен';
const short = id => id.slice(0, id.indexOf('-') + 9);

function chatIdentity(chat) {
  const name = esc(chat.name === 'Чат без названия' ? 'Чат · ' + chat.key.slice(0, 6) : chat.name);
  const iconName = providers.has(chat.provider) ? chat.provider : 'bot';
  return `<span class="hostIcon">${icon(iconName)}</span>
    <span class="hostName"><strong title="${name}">${name}</strong>
      <small class="${chat.waiting ? 'waiting' : ''}">${esc(provider(chat))} · ${chat.waiting ? 'Ожидает' : 'В работе'} · Агентов ${chat.count}</small></span>`;
}

function hostTeam(chat) {
  const states = {working:'В работе',idle:'Нет активного хода',finished:'Завершён',unconfirmed:'Статус не подтверждён'};
  function tree(nodes) {
    return `<ul>${nodes.map(a => `<li><div>${icon('bot')}<strong>${esc(a.name)}</strong>
      <span class="tag ${a.state === 'working' ? 'live' : 'quiet'}">${states[a.state]}</span></div>
      ${a.children.length ? tree(a.children) : ''}</li>`).join('')}</ul>`;
  }
  return `<article class="hostTeam" data-chat-team="${chat.key}" tabindex="-1">
    <div class="chat" data-host="${chat.provider}">${chatIdentity(chat)}</div>
    ${chat.count ? tree(chat.agents) : '<p>Нет подтверждённых субагентов в этом чате.</p>'}
    </article>`;
}

function chatGaps(frame) {
  return Object.entries(frame.chatSources || {}).filter(([,state]) => state !== 'available')
    .map(([host,state]) => provider({provider:host}) +
      (state === 'partial' ? ' · часть данных недоступна' : ' · нет данных'));
}

function chatSummary(frame, show) {
  const panel = $('#chatPanel');
  const chats = frame.chats || [];
  const gaps = chatGaps(frame);
  panel.hidden = !show || (!chats.length && !gaps.length);
  panel.innerHTML = panel.hidden ? '' : `<div class="chatList">${chats.map(c =>
    `<button type="button" class="chat" data-host="${c.provider}" data-chat="${c.key}" title="Посмотреть агентов чата">
      ${chatIdentity(c)}${icon('right')}</button>`).join('')}</div>
    ${gaps.length ? `<p>${esc(gaps.join('　 /　 '))}</p>` : ''}`;
}

function empty(glyph, title, description) {
  return `<div class="placeholder"><span class="emptyGlyph">${icon(glyph)}</span>
    <h3>${esc(title)}</h3><p>${esc(description)}</p></div>`;
}

function controls() {
  const desk = $('#desk');
  const panels = $$('#desk .panel');
  let order = [...panels];
  let zoom = null;
  let view = 'overview';

  function layout() {
    const only = view === 'queue' ? 'tasks' : zoom;
    desk.hidden = !['overview', 'queue'].includes(view);
    desk.classList.toggle('solo', !!only);
    $('#reset').hidden = view !== 'overview';
    order.forEach((panel, i) => {
      panel.dataset.slot = i;
      panel.hidden = !!only && panel.id !== only;
      const button = panel.querySelector('.expand');
      button.title = zoom === panel.id ? 'Вернуть размеры' : 'Развернуть панель';
      button.setAttribute('aria-label', button.title);
      button.innerHTML = icon(zoom === panel.id ? 'shrink' : 'expand');
    });
  }

  function swap(panel, target) {
    const i = order.indexOf(panel), j = order.indexOf(target);
    if (i < 0 || j < 0 || i === j) return;
    [order[i], order[j]] = [target, panel];
    layout();
  }

  for (const panel of panels) {
    const head = panel.querySelector('.panelHead');
    const grip = document.createElement('button');
    grip.className = 'square grip';
    grip.title = 'Перетащите на другую панель или нажмите для обмена со следующей';
    grip.setAttribute('aria-label', 'Переместить панель');
    grip.innerHTML = icon('grip');
    head.prepend(grip);
    const expand = document.createElement('button');
    expand.className = 'square expand';
    expand.onclick = () => {
      zoom = zoom ? null : panel.id;
      layout();
    };
    head.append(expand);
    let start, target, moved;
    grip.onpointerdown = e => {
      if (!e.isPrimary || e.button !== 0) return;
      start = [e.clientX, e.clientY];
      moved = false;
      grip.setPointerCapture(e.pointerId);
    };
    grip.onpointermove = e => {
      if (!start || !e.isPrimary) return;
      if (!moved && Math.hypot(e.clientX - start[0], e.clientY - start[1]) < 5) return;
      moved = true;
      desk.classList.add('dragging');
      target?.classList.remove('over');
      target = document.elementFromPoint(e.clientX, e.clientY)?.closest('#desk .panel');
      if (target !== panel) target?.classList.add('over');
    };
    grip.onlostpointercapture = grip.onpointercancel = grip.onpointerup = e => {
      if (!start) return;
      if (e.type === 'pointerup' && moved) swap(panel, target);
      desk.classList.remove('dragging');
      target?.classList.remove('over');
      start = target = null;
    };
    grip.onclick = e => {
      if (!moved || !e.detail) swap(panel, order[(order.indexOf(panel) + 1) % order.length]);
    };
  }

  for (const split of $$('.split')) {
    const axis = split.dataset.axis, horizontal = axis === 'wide';
    const [min, max, initial] = horizontal ? [35, 74, 66] : [33, 72, 60];
    function size(number) {
      const percent = Math.max(min, Math.min(max, Math.round(number)));
      desk.style.setProperty('--' + axis, percent + '%');
      split.setAttribute('aria-valuenow', percent);
    }
    split.setAttribute('aria-valuemin', min);
    split.setAttribute('aria-valuemax', max);
    split.ondblclick = () => size(initial);
    split.onpointerdown = e => {
      if (e.isPrimary && !e.button) split.setPointerCapture(e.pointerId);
    };
    split.onpointermove = e => {
      if (!split.hasPointerCapture(e.pointerId)) return;
      const box = desk.getBoundingClientRect();
      size(100 * (horizontal ? (e.clientX - box.left) / box.width : (e.clientY - box.top) / box.height));
    };
    split.onkeydown = e => {
      const n = Number(split.getAttribute('aria-valuenow'));
      const values = {Home:min, End:max, ArrowLeft:n - 2, ArrowRight:n + 2, ArrowDown:n + 2, ArrowUp:n - 2};
      if (!Object.hasOwn(values, e.key)) return;
      e.preventDefault();
      size(values[e.key]);
    };
    size(initial);
  }
  $('#reset').onclick = () => {
    order = [...panels];
    zoom = null;
    $$('.split').forEach(split => split.ondblclick());
    layout();
  };
  return (next, reveal = false) => {
    if (reveal) zoom = null;
    view = next;
    layout();
  };
}

function chart(tasks, current) {
  const keys = [
    ['В работе', '#60e5b3', 0], ['Ready · в очереди', '#85b3ff', 0],
    ['Pending', '#bca2ff', 0], ['Другие статусы', '#8b99ae', 0]
  ];
  for (const task of tasks) {
    const i = current && task.active ? 0 : task.status === 'Ready' ? 1 : task.status === 'Pending' ? 2 : 3;
    keys[i][2]++;
  }
  if (!current) keys[1][0] = 'Ready';
  if (!keys[3][2]) keys.pop();
  let offset = 0;
  const rings = keys.map(([, color, count]) => {
    if (!count) return '';
    const size = count * 100 / tasks.length;
    const ring = `<circle cx="50" cy="50" r="44" stroke="${color}" pathLength="100"
      stroke-dasharray="${size} 100" stroke-dashoffset="${-offset}"/>`;
    offset += size;
    return ring;
  });
  return `<div class="chart"><svg aria-hidden="true" viewBox="0 0 100 100" fill="none" stroke-width="7">
    <circle cx="50" cy="50" r="44" stroke="#293341"/>${rings.join('')}</svg>
    <span><strong>${tasks.length}</strong>Всего задач</span></div>` +
    keys.map(([title, color, count], i) => `<div class="key k${i}">${title}<strong>${
      !current && !i ? '—' : count}</strong></div>`).join('');
}

const workStates = {
  assigned:'Назначен', picked:'Принял', running:'В работе', waiting:'Ожидание', idle:'Пауза',
  stale:'Нет сигнала', stalled:'Задержка', stopped:'Остановлен', completed:'Завершил', unverified:'Нет подтверждения'
};
const reasons = {question:'Нужен ответ', blocker:'Блокировка', dependency:'Ждёт зависимость',
  resource:'Ждёт ресурс', blocked:'Блокировка', waiting:'Ожидание', 'awaiting-validation':'Ждёт проверку'};
const ownerOf = task => task.session || task.owner;
const agentsOf = run => (run.work || []).flatMap(w => w.agents);
const ref = id => short(id) + '…' + id.slice(-4);

function sessionMap(run, tasks, live, inspected, compact) {
  const titles = new Map(tasks.map(t => [t.id, t.title]));
  function tile(a) {
    const status = !live ? 'Снимок' : workStates[a.status];
    const working = live && a.status === 'running';
    const style = working ? 'live' : live && ['waiting','stalled','stale'].includes(a.status) ? 'wait' : 'quiet';
    const role = a.role === 'supervisor' ? 'Координатор' : 'Исполнитель';
    const glyph = live && providers.has(a.provider) ? a.provider : 'bot';
    return `<button class="agent" data-agent="${esc(a.key)}" aria-pressed="${inspected === a.key}">
      ${icon(glyph)}<span><strong>${esc(a.name)}</strong><small>${role}${live && a.provider ? ' · ' + esc(provider(a)) : ''}</small></span>
      <span class="tag ${style}">${working ? '<i class="spin" aria-hidden="true"></i>' : ''}${esc(status)}</span></button>`;
  }
  return `<div class="topology${compact ? ' flat' : ''}" data-map="${esc(run.id)}">` +
    run.work.map(work => {
      const children = new Map();
      for (const agent of work.agents) {
        if (!children.has(agent.parent)) children.set(agent.parent, []);
        children.get(agent.parent).push(agent);
      }
      const tree = (children.get(null) || []).map(a => tile(a) + (children.has(a.key) ?
        `<div class="branch">${children.get(a.key).map(tile).join('')}</div>` : '')).join('');
      const selected = work.agents.find(a => a.key === inspected);
      const info = selected ? `<div class="inspection" role="status">${icon('bot')}
        <strong>${esc(selected.name)}</strong>${esc(live ? provider(selected) : 'Последний снимок')}
        <span>${esc(titles.get(work.target) || work.target)}</span>
        <code>${esc(work.child)}</code>
        ${live ? `<button class="link" data-log-agent="${esc(selected.key)}" data-owner="${esc(run.id)}">События агента</button>
          <button class="link" data-log-task="${esc(work.target)}">События задачи</button>` : ''}</div>` : '';
      const tasks = work.tasks.map(tid => `<span title="${esc(tid)}">${esc(titles.get(tid) || ref(tid))}</span>`).join('');
      const waits = live ? work.waits.map(w => reasons[w]).join(' · ') : '';
      return `<section class="work"><div class="area">${icon('layers')}<b>${esc(work.area)}</b>
        ${tasks}<em>${esc(waits || (work.incomplete ? 'Связь не подтверждена' : ''))}</em></div>${tree}${info}</section>`;
    }).join('') + '</div>';
}

function groups(rows, by) {
  const keys = new Map();
  for (const task of rows) {
    let labels = [];
    if (by === 'batch') labels = task.batches || [];
    if (by === 'topic' && task.topic) labels = [task.topic];
    if (!labels.length) labels = [null];
    for (const label of labels) {
      if (!keys.has(label)) keys.set(label, []);
      keys.get(label).push(task);
    }
  }
  return [...keys.entries()];
}

function destination(task, frame, sourceKey) {
  if (frame.status !== 'current') return {reason:'Снимок устарел. Обновите проект.'};
  const row = frame.tasks.find(t => t.id === task.id);
  if (!row) {
    const next = frame.tasks.filter(t => t.parents?.includes(task.id));
    return {reason:next.length ? 'Задача переведена в Ready' : 'Задачи больше нет в очереди', next};
  }
  if (!row.owner) return {row, reason:task.owner ? 'Сессия освободила задачу' : 'Задача свободна'};
  if (row.owner !== task.owner || ownerOf(row) !== ownerOf(task)) {
    return {row, reason:'Назначение изменилось. Выберите задачу ещё раз.'};
  }
  const pin = inspect(frame, ownerOf(row));
  if (!pin || sourceKey !== pin.run.key) return {row, reason:'Сессия изменилась или недоступна'};
  const worker = task.worker && task.worker === row.worker && (pin.run.work || []).some(work =>
    work.child === row.owner && work.target === row.id && work.agents.some(a =>
      a.key === row.worker && a.role === 'worker' && ['running', 'picked'].includes(a.status)));
  return {pin, agent:worker ? row.worker : null};
}

const eventNames = {
  'run-started':'Директор начал работу', 'workers-changed':'Изменён лимит исполнителей',
  'run-completed':'Запуск завершён', 'batch-run-completed':'Группа завершена',
  'dispatch-prepared':'Подготовлена передача', 'dispatch-invoking':'Начата передача',
  'dispatch-recorded':'Передача подтверждена', 'dispatch-failed':'Передача не состоялась',
  'supervision-assign':'Агент назначен', 'supervision-pickup':'Агент принял работу',
  'supervision-progress':'Есть результат работы', 'supervision-wait':'Агент ожидает',
  'supervision-stalled':'Нет подтверждения работы', 'supervision-heartbeat':'Агент на связи',
  'supervision-recover':'Восстановление агента', 'supervision-submit':'Агент передал результат',
  'question-prepared':'Подготовлен вопрос', 'question-held':'Ожидается ответ',
  'question-failed':'Не удалось передать вопрос', 'answer-recorded':'Ответ получен',
  'answer-delivered':'Ответ передан', 'child-released':'Подпроект освобождён',
  'assignment-completed':'Назначение завершено', 'queue-effects-completed':'Очередь обновлена',
  'batch-queue-effects-completed':'Группа обновлена', 'implement-all-frontier':'Состав группы уточнён',
  'run-paused':'Запуск приостановлен', 'run-resumed':'Работа продолжена', 'run-cancelled':'Запуск отменён',
  begin:'Начата работа над задачей', outcome:'Результат записан', 'check-start':'Начата проверка',
  'check-end':'Проверка завершена', changed:'Задача изменена', removed:'Задача снята с очереди',
  created:'Задача добавлена', progress:'Этап работы изменён', checkpoint:'Состояние сохранено'
};
const outcomes = {completed:'Выполнена', cancelled:'Отменена', merged:'Объединена',
  superseded:'Заменена', deferred:'Отложена', blocked:'Блокировка', unknown:'Без статуса'};
const checks = {pass:'Пройдена', fail:'Ошибка', red:'Контроль до правки', blocked:'Блокировка'};
function span(seconds) {
  if (seconds == null) return 'Нет данных';
  if (seconds < 1) return Math.round(seconds * 1000) + ' мс';
  const s = Math.floor(seconds);
  return [s >= 3600 && Math.floor(s / 3600) + ' ч', s >= 60 && Math.floor(s / 60) % 60 + ' мин',
    s % 60 + ' с'].filter(Boolean).join(' ');
}
function localTime(stamp) {
  return stamp ? new Date(stamp).toLocaleString('ru-RU', {day:'2-digit', month:'short', hour:'2-digit',
    minute:'2-digit', second:'2-digit'}) : 'Без даты';
}
function copyRef(id) {
  return id ? `<button class="copyRef" data-idcopy="${esc(id)}" title="Скопировать ${esc(id)}">
    ${esc(ref(id))}${icon('copy')}</button>` : '';
}

function journal(panel, send, snapshot, copy, blocked) {
  let tab, scope, archive, picked, stream, fault, pending, last;
  let mode = 'all', metric = 'seconds', host = '';
  const active = () => tab === 'events' || tab === 'history';
  function cancel() {
    pending?.abort();
    pending = null;
  }
  function reset() {
    cancel();
    tab = archive = picked = stream = fault = last = null;
    mode = 'all';
    scope = {};
  }
  function choose(next, query = {}) {
    reset();
    tab = next;
    scope = query;
    mode = query.agent ? 'agent' : query.task ? 'task' : query.run ? 'run' : 'all';
  }
  function choices(frame) {
    if (mode === 'all') return [];
    const runs = frame.runs;
    const people = runs.flatMap(r => agentsOf(r).map(a => ({...a, run:r.id})));
    return mode === 'run' ? runs.map(r => [r.id, provider(r) + ' · ' + ref(r.id)]) :
      mode === 'agent' ? people.map(a => [a.key, a.name + ' · ' + provider(a) + ' · ' + ref(a.run)]) :
      frame.tasks.map(t => [t.id, t.title + ' · ' + ref(t.id)]);
  }
  function controls(frame) {
    const options = (values, id) => values.map(([key, title]) =>
      `<option value="${esc(key)}" ${key === id ? 'selected' : ''}>${esc(title)}</option>`).join('');
    const available = choices(frame);
    const value = scope[mode];
    const missing = mode !== 'all' && !available.some(([id]) => id === value);
    return `<div class="journalTools">
      <div class="segment">${Object.entries({all:'Открытые сессии',run:'Сессия',agent:'Агент',task:'Задача'})
        .map(([k,name]) => `<button data-kind="${k}" aria-pressed="${mode === k}">${name}</button>`).join('')}</div>
      ${mode === 'all' ? '' : `<select id="logScope" aria-label="Область ленты">
       ${missing ? '<option value="">Выберите источник</option>' : ''}${options(available,value)}</select>`}
      <button class="action showLog" data-read ${missing || pending ? 'disabled' : ''}>
        ${icon('pulse')}${stream ? 'Обновить ленту' : 'Показать события'}</button>
      </div>`;
  }
  function notice(text) {
    return `<p class="journalNote">${icon('help')}${esc(text)}</p>`;
  }
  function paging(page, type) {
    return page.next ? `<button class="action earlier" data-earlier="${type}" ${pending ? 'disabled' : ''}>
      ${icon('down')}Показать более ранние</button>` : '';
  }
  function feed(frame) {
    if (!stream) return pending || fault ? '' :
      empty('pulse', 'Какие события показать?', 'Выберите открытые сессии, отдельную сессию, агента с его подчинёнными или задачу у разных исполнителей.');
    const runs = new Map(frame.runs.map(r => [r.id,r]));
    const titles = new Map(frame.tasks.map(t => [t.id,t.title]));
    const rows = stream.rows.map(e => {
      const session = runs.get(e.session);
      const name = e.unit || (e.source === 'core' ? 'Core' : 'Директор');
      const host = e.unit ? e.provider : e.ownerProvider || (session?.id === e.run ? session.provider : null);
      const check = e.check && [e.check, checks[e.result]].filter(Boolean).join(' · ');
      const duration = e.seconds == null ? '' :
        (e.unit ? 'Попытка агента · ' : 'Проверка · ') + span(e.seconds);
      const subtitle = [e.area, e.task && titles.get(e.task), check, duration].filter(Boolean).join(' · ');
      const wait = /wait|question|paused|blocked|stalled/.test(e.kind);
      const glyph = wait ? 'clock' : e.check ? 'shield' : e.unit ? 'bot' : e.source === 'core' ? 'layers' : 'branch';
      return `<li class="logItem ${wait ? 'held' : e.unit ? 'individual' : e.source}">
        <i>${icon(glyph)}</i><div class="fact"><strong>${esc(eventNames[e.kind] || phases[e.kind] || 'Событие директора')}</strong>
        <div class="byline"><b>${esc(name)}</b>${e.generation ? ' · №' + e.generation : ''}
          ${e.actor ? `<span>${esc(e.actor)}</span>` : ''}
          ${host ? `<span>${esc(provider({provider:host}))}</span>` : ''}
          ${copyRef(e.run)}${e.session !== e.run ? copyRef(e.session) : ''}${copyRef(e.task)}</div>
        ${subtitle ? `<p>${esc(subtitle)}</p>` : ''}</div>
        <div class="when"><time>${localTime(e.time)}</time><small>${e.source === 'core' ? 'Core' : 'Директор'} · ${e.sequence ? '№' + e.sequence : 'без номера'}</small></div>
        </li>`;
    }).join('');
    return `${stream.partial ? notice('Порядок подтверждён только внутри каждого источника. У каждой записи указан запуск.') : ''}
      ${stream.gap ? notice('Часть записей недоступна. Последовательность неполная.') : ''}
      ${rows ? `<ol class="timeline">${rows}</ol>` : empty('pulse', 'Нет событий на этой странице',
        stream.next ? 'Посмотрите более ранние записи.' : 'Для выбранной области нет подтверждённых событий.')}
      ${paging(stream, 'events')}`;
  }
  function historyList() {
    if (!archive) return pending || fault ? '' : `<div class="startLog">
      ${empty('clock', 'Завершённые задачи', 'Сравните результаты последних задач или откройте одну из них, чтобы увидеть проверки и события.')}
      <button class="action showLog" data-read>${icon('clock')}Показать историю</button></div>`;
    return `<div class="archiveList"><div class="journalBar"><h2>${icon('layers')}Результаты
      <span class="counter">${archive.rows.length}</span></h2></div>
      <div class="results" tabindex="0">${archive.gap ? notice('Пропущены неполные, повреждённые или слишком большие записи.') : ''}
      ${archive.rows.map((r,i) => `<button class="past" data-past="${i}" aria-pressed="${picked === r}">
        <span class="phase ${r.status === 'completed' ? 'live' : 'quiet'}">${outcomes[r.status]}</span>
        <time>${localTime(r.time)}</time><strong>${esc(r.title)}</strong>
        <code>${ref(r.task)}</code><span>${r.linked ? 'Открыть' : 'Без связи с запуском'} ${icon('right')}</span></button>`).join('')
        || empty('clock', 'Нет записей', archive.next ? 'Проверьте предыдущую страницу.' : 'Результаты появятся после завершения задач.')}
      ${paging(archive, 'history')}</div></div>`;
  }
  function comparison() {
    const rows = archive.rows;
    if (!rows.length) return empty('clock', 'Сравнение задач', 'Для сравнения нужны результаты из истории.');
    const supported = rows.some(row => row.usage);
    const hosts = [...new Set(rows.map(r => r.usage?.provider).filter(Boolean))];
    const tokens = metric === 'tokens' && supported;
    const sample = rows.map((row,i) => ({row, i, value:tokens ? row.usage?.tokens : row.seconds}))
      .filter(({row}) => !host || row.usage?.provider === host);
    const known = sample.filter(item => item.value != null).sort((a,b) => b.value - a.value);
    const max = known[0]?.value || 1;
    const waiting = rows.filter(r => r.detail && r.status === 'completed' && r.seconds === undefined).length;
    const more = !tokens && archive.cursors.length && waiting;
    const description = tokens ? 'Вход, запись и чтение кэша, выход. Только подтверждённые суммы.' :
      'Время от начала задачи до результата, включая ожидание.';
    return `<section class="comparison">
      <div class="journalBar"><h2>${icon('pulse')}Сравнение задач</h2>
      ${supported ? `<div class="segment"><button data-metric="seconds" aria-pressed="${!tokens}">Длительность</button>
        <button data-metric="tokens" aria-pressed="${tokens}">Токены</button></div>` : ''}
      ${hosts.length ? `<select id="rankProvider" aria-label="Провайдер для сравнения">
        <option value="">Все провайдеры</option>${hosts.map(id =>
          `<option value="${esc(id)}" ${host === id ? 'selected' : ''}>${esc(providers.get(id))}</option>`).join('')}</select>` : ''}</div>
      <div class="ranking">
        <div class="coverage" role="status">
          <div>В выборке<strong>${sample.length}</strong></div>
          <div>С данными<strong>${known.length}</strong></div>
          <div>Без данных<strong>${sample.length-known.length}</strong></div>
        </div>
        <p>${description} Учитываются загруженные результаты проекта.</p>
        ${more ? `<div class="calculate">
          <button class="action showLog" data-compare ${pending ? 'disabled' : ''}>${icon('clock')}
          ${archive.started ? 'Продолжить расчёт' : 'Рассчитать время'}</button>
          <span>${pending ? 'Читаем события…' : 'Осталось проверить в истории · ' + waiting}</span></div>` : ''}
        ${known.map(({row,i,value},pos) => `<button class="rankRow" data-past="${i}">
          <span class="rankNumber">${pos + 1}</span><span class="rankName"><strong>${esc(row.title)}</strong>
          <small>${row.usage?.provider ? esc(provider(row.usage)) + ' · ' : ''}${ref(row.task)}</small></span>
          <b>${tokens ? value.toLocaleString('ru-RU') : span(value)}</b>${icon('right')}
          <progress aria-hidden="true" value="${value}" max="${max}"></progress></button>`).join('')}
        ${known.length ? '' : `<div class="rankEmpty">${icon('clock')}
          ${more ? 'После расчёта здесь появятся задачи по убыванию длительности.' :
          'В этой выборке нет подтверждённых значений.'}</div>`}
      </div></section>`;
  }
  function breakdown(usage) {
    if (!usage) return '';
    const labels = {fresh_input:'Новый ввод', cache_write:'Запись в кэш', cache_read:'Чтение из кэша', output:'Вывод'};
    return `<section class="breakdown"><h3>Токены${usage.provider ? ' · ' + esc(provider(usage)) : ''}
      <strong>${usage.tokens.toLocaleString('ru-RU')}</strong></h3>
      <ul>${Object.entries(labels).map(([field,label]) =>
        `<li>${label}<b>${usage.counters[field].toLocaleString('ru-RU')}</b></li>`).join('')}</ul></section>`;
  }
  async function calculate(token) {
    // At most four sequential pages per explicit action. Never schedule a refresh.
    archive.started = true;
    const byKey = new Map(archive.rows.filter(r => r.detail).map(r => [r.detail, r]));
    for (let i = 0; i < 4 && archive.cursors.length && !document.hidden; i++) {
      const result = await send({cursor:archive.cursors[0]}, token.signal);
      if (token !== pending) return;
      if (result.status !== 'current') throw new Error();
      for (const value of result.rows) byKey.get(value.detail).seconds = value.seconds;
      if (result.next) archive.cursors[0] = result.next;
      else archive.cursors.shift();
    }
  }
  function detail(frame) {
    if (!picked) return comparison();
    const c = picked.checks.map(item =>
      `<li><span>${esc(item.name)}</span><b>${checks[item.result] || 'Нет данных'}</b></li>`).join('');
    const elapsed = stream?.seconds ?? picked.seconds;
    const timing = elapsed != null ? span(elapsed) : pending ? 'Загрузка…' : stream?.next ? 'Нужны ранние события' : 'Нет данных';
    return `<div class="resultHead">
      <button class="link" data-back-comparison>${icon('back')}К сравнению</button>
      <h2>${esc(picked.title)}</h2><div class="byline">${copyRef(picked.task)} ${copyRef(picked.run)}</div>
      <div class="resultStats"><div>Длительность с ожиданием<strong id="duration">${timing}</strong></div>
      <div>Завершение<strong>${localTime(picked.time)}</strong></div></div>
      ${breakdown(picked.usage)}
      ${c ? `<h3>Проверки</h3><ul>${c}</ul>` : ''}
      ${picked.limitations ? notice('В результате отмечены ограничения · ' + picked.limitations + '. Подробности хранятся в проекте.') : ''}
      </div>${picked.linked ? feed(frame) : notice('Нет точной связи с завершением запуска. Расчёт времени недоступен.')}`;
  }
  function render() {
    panel.classList.toggle('journal', active());
    if (!active()) return;
    const frame = snapshot();
    if (frame.status !== 'current') {
      panel.innerHTML = empty('shield', 'Нет актуального снимка', 'Обновите проект перед чтением событий.');
      return;
    }
    const before = panel.querySelector('.results')?.scrollTop || 0;
    const feedTop = panel.querySelector('.activity')?.scrollTop || 0;
    panel.innerHTML = `${pending ? '<div class="reading" role="status"><i class="spin"></i>Чтение…</div>' : ''}
      ${fault ? `<div class="journalError" role="alert">${esc(fault)}
      <button class="link" data-read>Загрузить заново</button></div>` : ''}
      ${tab === 'events' ? controls(frame) + `<div class="activity" tabindex="0">${feed(frame)}</div>` :
        `<div class="archive ${archive ? '' : 'landing'}">${historyList()}
        ${archive ? `<div class="activity" tabindex="0">${detail(frame)}</div>` : ''}</div>`}`;
    if (panel.querySelector('.results')) panel.querySelector('.results').scrollTop = before;
    if (panel.querySelector('.activity')) panel.querySelector('.activity').scrollTop = feedTop;
  }
  async function read(query, section, append = false) {
    if (blocked() || document.hidden || !active() || snapshot().status !== 'current') return;
    cancel();
    fault = null;
    const token = pending = new AbortController();
    const timeout = setTimeout(() => token.abort(), 10000);
    render();
    try {
      if (section === 'compare') return await calculate(token);
      const data = await send(query, token.signal);
      if (token !== pending) return;
      if (data.status !== 'current') throw new Error();
      const prev = section === 'history' ? archive : stream;
      if (append && prev) {
        data.rows = prev.rows.concat(data.rows);
        data.partial ||= prev.partial;
        data.gap ||= prev.gap;
      }
      if (section === 'history') {
        data.cursors = [...(prev?.cursors || [])];
        if (data.compare) data.cursors.push(data.compare);
        data.started = prev?.started;
        archive = data;
      } else {
        stream = data;
        if (picked && !data.next) picked.seconds = data.seconds;
      }
      last = section;
    } catch {
      if (token !== pending) return;
      archive = picked = stream = null;
      fault = 'Источник изменился или недоступен. Обновите список.';
    } finally {
      clearTimeout(timeout);
      if (token === pending) {
        pending = null;
        render();
      }
    }
  }
  function show() {
    if (blocked()) return;
    if (mode !== 'all' && !choices(snapshot()).some(([key]) => key === scope[mode])) {
      stream = last = null;
      fault = 'Источник больше недоступен. Выберите другой.';
      render();
      return;
    }
    picked = stream = null;
    if (tab === 'history') {
      archive = null;
      metric = 'seconds';
      host = '';
    }
    return read({view:tab,...scope}, tab);
  }
  function scopeBy(key, id) {
    if (key !== 'agent') return key === 'all' || !id ? {} : {[key]:id};
    return {agent:id, run:snapshot().runs.find(r => agentsOf(r).some(a => a.key === id))?.id};
  }
  panel.addEventListener('change', e => {
    if (e.target.id === 'rankProvider') {
      host = e.target.value;
      render();
      panel.querySelector('#rankProvider')?.focus();
      return;
    }
    if (e.target.id !== 'logScope') return;
    scope = scopeBy(mode, e.target.value);
    cancel();
    stream = fault = last = null;
    render();
    panel.querySelector('#logScope')?.focus();
  });
  panel.addEventListener('click', e => {
    if (!active() || blocked()) return;
    const button = e.target.closest('button');
    if (!button) return;
    const {idcopy,kind,past,earlier} = button.dataset;
    if (button.hasAttribute('data-compare')) return read(null, 'compare');
    if (button.dataset.metric) {
      metric = button.dataset.metric;
      render();
      panel.querySelector('[data-metric="' + metric + '"]')?.focus();
      return;
    }
    if (button.hasAttribute('data-back-comparison')) {
      cancel();
      picked = stream = null;
      render();
      const pane = panel.querySelector('.activity');
      pane.scrollTop = 0;
      pane.focus({preventScroll:true});
      return;
    }
    if (idcopy) return copy(idcopy);
    if (kind) {
      cancel();
      mode = kind;
      const frame = snapshot();
      const first = {run:frame.runs[0]?.id, task:frame.tasks[0]?.id,
        agent:frame.runs.flatMap(agentsOf)[0]?.key};
      scope = scopeBy(kind, first[kind]);
      stream = fault = last = null;
      render();
      panel.querySelector('[data-kind="' + kind + '"]')?.focus();
    } else if (button.hasAttribute('data-read')) show();
    else if (earlier) {
      const cursor = (earlier === 'history' ? archive : stream).next;
      if (cursor) read({cursor}, earlier, true);
    } else if (past != null) {
      cancel();
      picked = archive.rows[Number(past)];
      stream = null;
      if (picked.detail) read({detail:picked.detail}, 'events');
      else render();
      const pane = panel.querySelector('.activity');
      pane.scrollTop = 0;
      if (innerWidth <= 760) pane.scrollIntoView({block:'start'});
    }
  });
  reset();
  return {choose, active, reset, render, show, cancel, opened:() => !!last};
}


function boot() {
  $$('[data-icon]').forEach(node => { node.outerHTML = icon(node.dataset.icon); });
  const layout = controls();
  const project = $('#project'), session = $('#session'), refresh = $('#refresh');
  const cards = $('#cards'), table = $('#table'), query = $('#query');
  const unavailable = {status:'unavailable', runs:[], tasks:[]};
  let inspected = null;
  let state = observe({}, unavailable);
  let view = 'overview', filter = 'all', mode = 'cards', updated = '', problem = '';
  let loading = false, stopped = false, request = null, pending = false;
  let key = location.hash.slice(1);
  try {
    if (key) sessionStorage.setItem('monitor', key);
    else key = sessionStorage.getItem('monitor');
  } catch { /* The launch fragment still works with storage disabled. */ }
  history.replaceState(null, '', '/');

  const scope = $('#scope'), group = $('#group');
  const chosen = new Set();
  let trail = null, groupsOnScreen = [], itemRows = new Map(), route = 0;
  let fallback = '', copyTimer;
  const log = journal($('#other'), (fields, signal) =>
    post('/history/' + project.value, signal, {'X-Monitor-View':JSON.stringify(fields)}), () => state.frame, copy, () => loading || stopped);
  function openLog(fields) {
    if (loading || stopped || state.frame.status !== 'current') return;
    route++;
    view = 'events';
    log.choose(view, fields);
    render();
    log.show();
  }
  $('#taskLog').onclick = () => { $('#details').close(); openLog({task:fallback}); };
  $('#sessionLog').onclick = () => openLog({run:state.pin.run.id});
  for (const box of [cards, $('#other')]) {
    box.addEventListener('click', event => {
      const button = event.target.closest('[data-log-agent],[data-log-task]');
      if (!button) return;
      event.stopImmediatePropagation();
      const {owner,logTask,logAgent} = button.dataset;
      openLog(logTask ? {task:logTask} : {agent:logAgent,run:owner});
    });
  }
  function selectionCount() {
    $('#copySelected').textContent = 'Скопировать ID · ' + chosen.size;
    $('#copySelected').disabled = $('#clearSelected').disabled = !chosen.size;
  }
  async function copy(value) {
    if (!value) return;
    const projectId = project.value;
    clearTimeout(copyTimer);
    $('#copyResult').textContent = '';
    try {
      await navigator.clipboard.writeText(value);
      if (projectId !== project.value || stopped) return;
      const feedback = $('#details').open ? $('#copyDetail') : $('#copyResult');
      const original = feedback === $('#copyDetail') ? 'Скопировать ID' : '';
      feedback.textContent = 'Скопировано';
      copyTimer = setTimeout(() => { feedback.textContent = original; }, 1800);
    } catch {
      if (projectId !== project.value || stopped) return;
      $('#manual').value = value;
      $('#manualCopy').showModal();
      $('#manual').select();
    }
  }
  function showTask(task, result) {
    const row = result.row || task;
    $('#copyDetail').textContent = 'Скопировать ID';
    $('#detailTitle').textContent = row.title;
    $('#detailText').textContent = result.reason;
    $('#detailId').textContent = fallback = row.id;
    $('#detailMeta').textContent = [row.status, row.owner, row.topic, ...(row.batches || [])].filter(Boolean).join(' · ');
    const next = result.next || [];
    $('#promotions').replaceChildren(...next.map(t => {
      const button = document.createElement('button');
      button.className = 'link';
      button.textContent = t.title + ' · ' + ref(t.id);
      button.onclick = () => { $('#details').close(); follow(t); };
      return button;
    }));
    $('#details').showModal();
  }
  async function follow(task) {
    if (loading || stopped || document.hidden) return;
    if (view === 'overview' && state.pin?.retired) {
      return showTask(task, {reason:'Последний снимок завершённой сессии'});
    }
    const sourceKey = state.frame.runs.find(r => r.id === ownerOf(task))?.key;
    const serial = ++route;
    const previous = {pin:state.pin, inspected, view, filter, term:query.value, scope:scope.value, group:group.value,
      y:table.scrollTop, x:table.scrollLeft, id:task.id};
    await load();
    if (route !== serial || stopped || document.hidden) return;
    const result = destination(task, state.frame, sourceKey);
    if (!result.pin) return showTask(task, result);
    trail = previous;
    view = 'overview';
    query.value = '';
    filter = 'all';
    layout(view, true);
    select(result.pin.run.id, result.agent);
    const target = $('#cards .agent[aria-pressed=true]') || $('#cards .run');
    target?.focus({preventScroll:true});
    target?.scrollIntoView({block:'nearest'});
  }
  $('#returnQueue').onclick = () => {
    const old = trail;
    trail = null;
    view = old.view;
    inspected = old.inspected;
    query.value = old.term;
    filter = old.filter;
    group.value = old.group;
    state.pin = observe({pin:old.pin}, state.frame).pin;
    render();
    if (view === 'queue') {
      scope.value = old.scope;
      renderTasks();
    }
    table.scrollLeft = old.x;
    table.scrollTop = old.y;
    const target = $$('#table [data-follow]').find(button => button.dataset.follow === old.id);
    (target || query).focus({preventScroll:true});
  };
  $('#copyDetail').onclick = () => copy(fallback);
  $('#copySelected').onclick = () => copy([...chosen].join('\n'));
  $('#clearSelected').onclick = () => { chosen.clear(); renderTasks(); };
  let lastTable;
  table.onchange = event => {
    const id = event.target.dataset.choose;
    if (!id) return;
    lastTable = null;
    if (event.target.checked) chosen.add(id);
    else chosen.delete(id);
    for (const box of $$('#table [data-choose]')) box.checked = chosen.has(box.dataset.choose);
    selectionCount();
  };
  table.onclick = event => {
    const button = event.target.closest('button');
    if (!button) return;
    const data = button.dataset;
    if (data.follow) return follow(itemRows.get(data.follow));
    if (data.copy) return copy(data.copy);
    const [label, rows] = groupsOnScreen[Number(data.group)];
    copy(data.key ? label : rows.map(t => t.id).join('\n'));
  };
  scope.onchange = group.onchange = () => { route++; renderTasks(); table.scrollTop = 0; };

  function renderTasks() {
    const {frame, pin} = state;
    const queue = view === 'queue';
    const chosenRun = scope.value;
    const selected = frame.runs.find(r => r.id === chosenRun);
    scope.replaceChildren(new Option('Весь проект', ''), ...frame.runs.map(r =>
      new Option(ref(r.id) + (r.objective ? ' · ' + r.objective : ''), r.id)));
    if (chosenRun && !selected) scope.add(new Option('Сессия закрыта · ' + ref(chosenRun), chosenRun));
    scope.value = chosenRun;
    scope.disabled = !chosenRun && !frame.runs.length;
    const scoped = !queue && pin;
    const rows = scoped ? pin.tasks : queue && chosenRun ? frame.tasks.filter(t => ownerOf(t) === chosenRun) : frame.tasks;
    const current = frame.status === 'current' && !scoped?.retired;
    $('#queueTools').hidden = !queue;
    $('#returnQueue').hidden = !trail || view !== 'overview';
    $('#taskTitle').textContent = scoped || queue && chosenRun ? 'Задачи сессии' : 'Задачи проекта';
    selectionCount();
    for (const button of $$('[data-filter]')) {
      const kind = button.dataset.filter;
      button.setAttribute('aria-pressed', kind === filter);
      button.querySelector('b').textContent = frame.version ?
        rows.filter(t => kind === 'all' || t.status === kind).length : '';
    }
    const term = query.value.trim().toLowerCase();
    const matches = rows.filter(t => (filter === 'all' || t.status === filter) &&
      (!term || [t.title, t.id, t.owner, t.session, t.topic, ...(t.parents || []), ...(t.batches || [])]
        .join(' ').toLowerCase().includes(term)));
    itemRows = new Map(matches.map(t => [t.id,t]));
    groupsOnScreen = groups(matches, queue ? group.value : 'none');
    if (!matches.length) {
      lastTable = null;
      table.innerHTML = !frame.version ? missing() : !rows.length ?
        empty('list', scoped || queue && chosenRun ? 'Нет задач у сессии' : 'В очереди нет задач', 'Данные на момент обновления.') :
        empty('search', 'Ничего не найдено', 'Измените запрос или выберите другой статус.');
      return;
    }
    // A chat can change while every visible task stays the same. Keep focus and DOM nodes.
    const signature = JSON.stringify([queue, current, group.value, groupsOnScreen, [...chosen]]);
    if (signature === lastTable) return;
    function row(t) {
      const active = current && t.active;
      const label = active ? 'В работе' : current && t.owner && t.status === 'Ready' ? 'Взята' :
        t.status === 'unknown' ? 'Неизвестен' : t.status;
      const kind = active ? 'live' : t.status === 'Ready' ? '' : t.status === 'Pending' ? 'pending' : 'wait';
      const id = esc(t.id), owner = ownerOf(t);
      const full = `<button data-copy="${id}" class="idCopy" title="Скопировать ${id}" aria-label="Скопировать ${id}">
        <code>${esc(ref(t.id))}</code>${icon('copy')}</button>`;
      const box = queue ? `<input type="checkbox" data-choose="${id}" aria-label="Выбрать для копирования ${id}"
        ${chosen.has(t.id) ? 'checked' : ''}>` : '';
      return `<tr><td>${box}${full}</td>
        <td><button class="taskLink" data-follow="${id}" title="${esc(t.title)}">
        ${active ? '<i class="spin" aria-hidden="true"></i>' : ''}<span>${esc(t.title)}</span>
        ${current && owner ? icon('arrow') : ''}</button></td>
        <td><span class="tag ${kind}">${esc(label)}</span></td>
        <td>${owner ? `<code title="${esc(owner)}">${esc(ref(owner))}</code>` : '—'}</td>
        <td>${t.priority ?? '—'}</td></tr>`;
    }
    table.innerHTML = `<table><thead><tr><th>${queue ? 'Для копирования · ' : ''}ID</th><th>Задача</th>
      <th>Статус</th><th>Сессия</th><th>Приоритет</th></tr></thead><tbody>` +
      groupsOnScreen.map(([key, tasks], i) => {
        const heading = queue && group.value !== 'none' ? `<tr class="group"><td colspan="5"><div>
          ${key ? `<button data-group="${i}" data-key="1" title="Скопировать ключ">${esc(key)} ${icon('copy')}</button>` :
            '<span>Без группы</span>'}
          <button data-group="${i}">Скопировать видимые ID · ${tasks.length}</button>
          </div></td></tr>` : '';
        return heading + tasks.map(row).join('');
      }).join('') + '</tbody></table>';
    lastTable = signature;
  }

  function missing() {
    return loading ? empty('refresh', 'Загрузка снимка…', '') :
      empty('shield', stopped ? 'Монитор остановлен' : 'Нет снимка проекта', '');
  }

  function renderSessions() {
    const {frame, pin, multiple} = state;
    const current = frame.status === 'current';
    const list = pin ? [pin.run] : frame.runs;
    const byRun = new Map(frame.runs.map(r => [r.id, []]));
    for (const task of frame.tasks) byRun.get(ownerOf(task))?.push(task);
    const teams = frame.runs.filter(r => r.work);
    const chats = current && frame.chatSources ? frame.chats : [];
    const showChats = !pin && view === 'overview' && current && !!frame.chatSources;
    chatSummary(frame, showChats);
    const agents = view === 'agents' && (teams.length || chats.length);
    const other = $('#other');
    other.classList.toggle('teams', !!agents);
    const gaps = current && view === 'agents' ? chatGaps(frame).join('　 /　 ') : '';
    if (agents) {
      const warning = gaps ? `<p class="hostGap">${esc(gaps)}</p>` : '';
      other.innerHTML = warning + chats.map(hostTeam).join('') + teams.map(r => `<article>
        <button class="link" data-target="${esc(r.id)}">${esc(r.objective || ref(r.id))} ${icon('arrow')}</button>
        ${sessionMap(r, byRun.get(r.id), current, inspected, mode === 'list')}</article>`).join('');
    } else if (view === 'agents' && current && frame.chatSources) {
      other.innerHTML = empty('bot', noTeam[1], gaps || 'Активных чатов с подтверждёнными данными нет. Для команд директора нужны --director и --run.');
    }
    const detailed = list.length === 1 && list[0].work;
    cards.classList.toggle('detailed', !!detailed);
    if (!current || inspected && ![...list, ...teams].some(r => agentsOf(r).some(a => a.key === inspected))) {
      inspected = null;
    }
    const single = list.length === 1;
    const label = r => current ? provider(r) : 'Последний снимок';
    $('.sessions').hidden = !multiple || view !== 'overview';
    session.disabled = !current;
    session.replaceChildren(new Option(`Все сессии · ${frame.runs.length}`, ''));
    for (const r of frame.runs) session.add(new Option(`${label(r)} · ${ref(r.id)}`, r.id));
    if (pin?.retired) session.add(new Option('Снимок · ' + short(pin.run.id), pin.run.id));
    session.value = pin?.run.id || '';
    $('#back').hidden = !pin || view !== 'overview';
    $('#mode').hidden = !detailed && (!multiple || !!pin);
    cards.classList.toggle('compact', !single && mode === 'list');
    $('#runTitle span').textContent = showChats ? `Чаты проекта · ${chats.length}` : pin?.retired ? 'Последний снимок сессии' :
      single ? 'Сессия проекта' : 'Сессии проекта';
    $('#runFoot').textContent = !frame.version ? 'Ожидание данных' : pin?.retired ?
      'Сессии больше нет среди активных. Показаны последние известные задачи.' :
      pin ? 'Показаны только задачи выбранной сессии' :
      showChats ? `Запуски Skill Tree · ${list.length}   /   Чат не всегда связан с задачей` :
      'Открытые сессии · ' + list.length + (list.length && current ? '     /     Выберите сессию для просмотра задач' : '');
    if (!list.length) {
      cards.innerHTML = !frame.version ? missing() :
        showChats ? empty('branch', 'Нет открытых запусков Skill Tree', 'Чаты могут работать без запуска задачи из очереди.') :
        empty('branch', 'Нет открытых сессий', 'Когда начнётся работа, обновите снимок проекта.');
      return;
    }
    cards.innerHTML = list.map(r => {
      const tasks = pin ? pin.tasks : byRun.get(r.id);
      const live = current && !pin?.retired;
      const focus = tasks.find(t => t.active) || tasks[0];
      const glyph = current && providers.has(r.provider) ? r.provider : 'branch';
      const workers = agentsOf(r).filter(a => a.role === 'worker');
      const working = workers.filter(a => a.status === 'running').length;
      const wait = r.work?.flatMap(w => w.waits)[0];
      const phase = !live ? 'Снимок' : wait ? reasons[wait] :
        r.phase === 'running' ? (working ? 'В работе' : 'Открыта') : r.phase === 'implement' && !focus?.active ? 'Реализация' : phases[r.phase];
      const style = !live ? 'quiet' : wait ? 'wait' : working || focus?.active ? 'live' :
        ['paused', 'blocked', 'waiting', 'validation-blocked'].includes(r.phase) ? 'wait' : '';
      const description = r.objective || focus?.title || (r.work ? 'Цель недоступна' : 'Нет назначенных задач');
      const counts = r.work && live ? 'Работают · ' + working + ' из ' + workers.length : 'Задач · ' + tasks.length;
      return `<button class="run${single ? ' single' : ''}${live ? '' : ' inactive'}"
        data-run="${esc(r.id)}" data-provider="${glyph}" aria-pressed="${!!pin}"
        ${current ? '' : 'disabled'} title="${pin ? 'Ко всем сессиям' : 'Показать задачи сессии'}">
        <span class="glyph">${icon(glyph)}</span>
        <span class="runText"><span title="${esc(description)}">${esc(description)}</span>
        <span class="meta">${r.work ? 'Директор · ' : ''}<code title="${esc(r.id)}">${esc(ref(r.id))}</code>${esc(label(r))}</span></span>
        <span class="runRight"><span class="phase ${style}">${esc(phase)}</span>${counts}</span>
        ${single && !detailed ? `<span class="runDetail"><code>${esc(r.id)}</code>${icon(pin ? 'back' : 'arrow')}</span>` : ''}
      </button>${detailed ? sessionMap(r, tasks, live, inspected, mode === 'list') : ''}`;
    }).join('');
  }

  function render(keepPanels = false) {
    const {frame, pin} = state;
    const focused = document.activeElement;
    const scroll = $$('.contents').map(el => [el, el.scrollTop, el.scrollLeft]);
    const status = stopped ? 'stopped' : loading ? 'loading' : frame.status;
    document.body.dataset.view = view;
    document.body.dataset.status = status;
    document.body.dataset.version = frame.version || '';
    $('#heading').textContent = view === 'overview' && pin ? ref(pin.run.id) : names[view];
    $('#total').hidden = !frame.version;
    $('#total').textContent = frame.tasks.length;
    $('#source').textContent = project.disabled ? '' : project.selectedOptions[0].textContent;
    $('#fresh').textContent = {loading:'Загрузка…', current:'Снимок в ' + updated,
      stale:'Данные устарели', unavailable:'Нет связи', stopped:'Остановлен'}[status];
    refresh.disabled = stopped || !key;
    refresh.setAttribute('aria-disabled', loading || refresh.disabled);
    $('#stop').disabled = stopped || !key || loading;
    refresh.querySelector('span').textContent = ['unavailable','stale'].includes(status) ? 'Повторить' : 'Обновить';
    $('#notice').textContent = problem;
    $('#notice').hidden = !problem;
    if (keepPanels && frame.version) return;
    layout(view);
    if (log.active() && !['events','history'].includes(view)) log.reset();
    if (!log.active() && ['events','history'].includes(view)) log.choose(view);
    $('#sessionLog').hidden = view !== 'overview' || !pin || pin.retired || frame.status !== 'current';
    $('#other').hidden = view !== 'agents' && !log.active();
    if (!log.active()) $('#other').innerHTML = view === 'agents' ? empty(...noTeam) : '';
    log.render();
    for (const button of $$('[data-view]')) {
      if (button.dataset.view === view) button.setAttribute('aria-current', 'page');
      else button.removeAttribute('aria-current');
    }
    renderSessions();
    $('#counts').innerHTML = frame.version ? chart(frame.tasks, frame.status === 'current') : missing();
    renderTasks();
    if (focused.dataset.run || focused.closest('[hidden]') || focused === session && session.disabled) {
      const target = $$('.run').find(r => r.dataset.run === focused.dataset.run);
      (target && !target.disabled && !target.closest('[hidden]') ? target : $('#heading')).focus({preventScroll:true});
    }
    for (const [el, y, x] of scroll) { el.scrollTop = y; el.scrollLeft = x; }
  }

  function select(id, agent = null) {
    route++;
    inspected = agent;
    state.pin = id ? inspect(state.frame, id) : null;
    render();
    table.scrollTop = cards.scrollTop = 0;
  }
  session.onchange = () => { trail = null; select(session.value); };
  $('#back').onclick = () => select('');
  function inspectAgent(e) {
    const agent = e.target.closest('[data-agent]');
    if (!agent) return;
    inspected = agent.dataset.agent === inspected ? null : agent.dataset.agent;
    const panel = agent.closest('#cards,#other');
    const chosen = agent.dataset.agent;
    const scroll = panel.scrollTop;
    renderSessions();
    panel.scrollTop = scroll;
    [...panel.querySelectorAll('[data-agent]')].find(a => a.dataset.agent === chosen)?.focus({preventScroll:true});
  }
  $('#other').onclick = e => {
    const link = e.target.closest('[data-target]');
    if (!link) return inspectAgent(e);
    view = 'overview';
    select(link.dataset.target, inspected);
  };
  $('#chatPanel').onclick = e => {
    const button = e.target.closest('[data-chat]');
    if (!button) return;
    const id = button.dataset.chat;
    $('nav [data-view="agents"]').click();
    const card = $$('[data-chat-team]').find(el => el.dataset.chatTeam === id);
    card?.focus();
    card?.scrollIntoView({block:'nearest'});
  };
  cards.onclick = e => {
    inspectAgent(e);
    const row = e.target.closest('[data-run]');
    if (row && !row.disabled) select(state.pin ? '' : row.dataset.run);
  };
  for (const button of $$('[data-view],[data-open]')) {
    button.onclick = () => {
      route++;
      trail = null;
      view = button.dataset.view || button.dataset.open;
      log.choose(view, view === 'events' && state.pin && !state.pin.retired ? {run:state.pin.run.id} : {});
      render();
    };
  }
  for (const button of $$('[data-mode]')) {
    button.onclick = () => {
      mode = button.dataset.mode;
      for (const b of $$('[data-mode]')) b.setAttribute('aria-pressed', b === button);
      render();
    };
  }
  query.oninput = () => { route++; renderTasks(); table.scrollTop = 0; };
  for (const button of $$('[data-filter]')) {
    button.onclick = () => {
      filter = button.dataset.filter;
      query.oninput();
    };
  }

  async function post(path, signal, fields = {}) {
    const response = await fetch(path, {
      method:'POST', mode:'same-origin', credentials:'omit', cache:'no-store', redirect:'error',
      referrerPolicy:'same-origin', headers:{Authorization:'Bearer ' + key,...fields}, signal
    });
    if (!response.ok) throw new Error('Local monitor unavailable');
    return response.status === 204 ? null : response.json();
  }

  async function load() {
    if (stopped || !key || document.hidden) return;
    if (loading) {
      pending = true;
      return;
    }
    request = new AbortController();
    const timeout = setTimeout(() => request.abort(), 10000);
    log.cancel();
    loading = true;
    render(true);
    try {
      if (project.disabled) {
        const items = await post('/projects', request.signal);
        project.replaceChildren(...items.map(p => {
          const duplicate = items.some(other => p.name === other.name && p.id !== other.id);
          return new Option(duplicate ? p.name + ' · ' + p.id : p.name, p.id);
        }));
        project.disabled = false;
      }
      const frame = await post('/snapshot/' + project.value, request.signal);
      if (pending || document.hidden) return;
      if (!frame.version) throw new Error('No consistent snapshot');
      state = observe(state, frame);
      if (frame.status === 'current' && chosen.size) {
        const ids = new Set(frame.tasks.map(t => t.id));
        for (const id of chosen) if (!ids.has(id)) chosen.delete(id);
      }
      if (frame.status === 'current') {
        updated = new Date().toLocaleTimeString('ru-RU');
        problem = '';
      } else {
        problem = 'Не удалось прочитать изменения. Показан последний доступный снимок.';
      }
    } catch {
      if (!pending) {
        const frame = state.frame;
        state = observe(state, frame.version ? {...frame, status:'stale'} : unavailable);
        problem = frame.version ? 'Обновление прервано. Показан снимок на ' + updated + '.' :
          'Данные проекта недоступны. Проверьте проект и локальный процесс, затем повторите попытку.';
      }
    } finally {
      clearTimeout(timeout);
      request = null;
      loading = false;
      render();
      if (pending) {
        pending = false;
        load();
      }
    }
  }

  function resetQueue() {
    lastTable = null;
    log.reset();
    route++;
    trail = null;
    chosen.clear();
    scope.replaceChildren();
    group.value = 'none';
    $('#copyResult').textContent = $('#manual').value = fallback = '';
    for (const dialog of [$('#manualCopy'), $('#details')]) dialog.close();
  }
  project.onchange = () => {
    resetQueue();
    inspected = null;
    state = observe({}, unavailable);
    query.value = updated = problem = '';
    table.scrollTop = cards.scrollTop = 0;
    filter = 'all';
    if (loading || document.hidden) render();
    load();
  };
  refresh.onclick = async () => {
    if (loading) return;
    const current = route;
    const reload = log.active() && log.opened();
    log.cancel();
    await load();
    if (reload && current === route && log.active() && state.frame.status === 'current') log.show();
  };
  $('#stop').onclick = () => $('#shutdown').showModal();
  $('#confirmStop').onclick = async () => {
    if (loading || stopped) return;
    log.cancel();
    loading = true;
    render(true);
    project.disabled = true;
    const stop = new AbortController();
    const timeout = setTimeout(() => stop.abort(), 10000);
    try {
      await post('/stop', stop.signal);
      stopped = true;
      resetQueue();
      key = problem = query.value = '';
      state = observe({}, unavailable);
      project.replaceChildren(new Option('Проект', ''));
      try { sessionStorage.removeItem('monitor'); } catch { /* Storage is optional. */ }
    } catch {
      problem = 'Не удалось подтвердить остановку. Остановите процесс в терминале сочетанием Ctrl+C.';
      project.disabled = false;
      state = observe(state, state.frame.version ? {...state.frame, status:'stale'} : unavailable);
    } finally {
      clearTimeout(timeout);
      loading = false;
      render();
    }
  };
  function visibility() {
    document.body.classList.toggle('hidden', document.hidden);
    if (document.hidden) {
      route++;
      pending = false;
      request?.abort();
      log.cancel();
      if (log.active()) log.render();
    } else if (project.disabled && !loading && key && !stopped) load();
  }
  document.addEventListener('visibilitychange', visibility);
  if (!key) problem = 'Откройте приватную ссылку, которую напечатал локальный монитор.';
  if (!key || document.hidden) render();
  visibility();
}

if (typeof module !== 'undefined') module.exports = {observe, inspect, groups, destination};
else boot();
