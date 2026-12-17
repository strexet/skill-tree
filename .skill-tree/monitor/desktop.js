'use strict';

// Static glyphs from the approved offline workspace.
const paths = {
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
    pin = inspect(frame, old.run.id) || {...old, retired: true};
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
const gaps = {
  agents:['bot', 'Нет данных об агентах', 'Снимок проекта содержит сессии. Состав команды и вложенность агентов пока неизвестны.'],
  events:['pulse', 'Лента недоступна', 'Снимок показывает текущее состояние. Журналы событий не загружены.'],
  history:['clock', 'История недоступна', 'Завершённые задачи и затраты не входят в текущий снимок.']
};
const provider = run => providers.get(run.provider) || run.provider || 'Провайдер неизвестен';
const short = id => id.slice(0, id.indexOf('-') + 9);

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
  return next => {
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
        <code>${esc(work.child)}</code></div>` : '';
      const tasks = work.tasks.map(tid => `<span title="${esc(tid)}">${esc(titles.get(tid) || ref(tid))}</span>`).join('');
      const waits = live ? work.waits.map(w => reasons[w]).join(' · ') : '';
      return `<section class="work"><div class="area">${icon('layers')}<b>${esc(work.area)}</b>
        ${tasks}<em>${esc(waits || (work.incomplete ? 'Связь не подтверждена' : ''))}</em></div>${tree}${info}</section>`;
    }).join('') + '</div>';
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

  function renderTasks() {
    const {frame, pin} = state;
    const scoped = view === 'overview' && pin;
    const rows = scoped ? pin.tasks : frame.tasks;
    const current = frame.status === 'current' && !scoped?.retired;
    $('#taskTitle').textContent = scoped ? 'Задачи сессии' : 'Задачи проекта';
    for (const button of $$('[data-filter]')) {
      const kind = button.dataset.filter;
      button.setAttribute('aria-pressed', kind === filter);
      button.querySelector('b').textContent = frame.version ?
        rows.filter(t => kind === 'all' || t.status === kind).length : '';
    }
    const term = query.value.trim().toLowerCase();
    const matches = rows.filter(t => (filter === 'all' || t.status === filter) &&
      (t.title + ' ' + t.id + ' ' + (t.owner || '')).toLowerCase().includes(term));
    if (!matches.length) {
      table.innerHTML = !frame.version ? missing() : !rows.length ?
        empty('list', scoped ? 'Нет задач у сессии' : 'В очереди нет задач', 'Данные на момент обновления.') :
        empty('search', 'Ничего не найдено', 'Измените запрос или выберите другой статус.');
      return;
    }
    table.innerHTML = `<table><thead><tr><th>ID</th><th>Задача</th><th>Статус</th><th>Сессия</th>
      <th>Приоритет</th></tr></thead><tbody>${matches.map(t => {
      const active = current && t.active;
      const label = active ? 'В работе' : t.status === 'unknown' ? 'Неизвестен' : t.status;
      const kind = active ? 'live' : t.status === 'Ready' ? '' : t.status === 'Pending' ? 'pending' : 'wait';
      return `<tr><td><code title="${esc(t.id)}">${esc(short(t.id))}</code></td>
        <td title="${esc(t.title)}">${active ? '<i class="spin" aria-hidden="true"></i>' : ''}${esc(t.title)}</td>
        <td><span class="tag ${kind}">${esc(label)}</span></td>
        <td>${t.owner ? `<code title="${esc(t.owner)}">${esc(short(t.owner))}</code>` : '—'}</td>
        <td>${t.priority ?? '—'}</td></tr>`;
    }).join('')}</tbody></table>`;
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
    const agents = view === 'agents' && teams.length;
    const other = $('#other');
    other.classList.toggle('teams', !!agents);
    if (agents) {
      other.innerHTML = teams.map(r => `<article>
        <button class="link" data-target="${esc(r.id)}">${esc(r.objective || ref(r.id))} ${icon('arrow')}</button>
        ${sessionMap(r, byRun.get(r.id), current, inspected, mode === 'list')}</article>`).join('');
    }
    const detailed = list.length === 1 && list[0].work;
    cards.classList.toggle('detailed', !!detailed);
    if (!current || inspected && ![...list, ...teams].some(r => agentsOf(r).some(a => a.key === inspected))) inspected = null;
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
    $('#runTitle span').textContent = pin?.retired ? 'Последний снимок сессии' :
      single ? 'Сессия проекта' : 'Сессии проекта';
    $('#runFoot').textContent = !frame.version ? 'Ожидание данных' : pin?.retired ?
      'Сессии больше нет среди активных. Показаны последние известные задачи.' :
      pin ? 'Показаны только задачи выбранной сессии' :
      'Открытые сессии · ' + list.length + (list.length && current ? '     /     Выберите сессию для просмотра задач' : '');
    if (!list.length) {
      cards.innerHTML = !frame.version ? missing() :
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
    $('#other').hidden = !gaps[view];
    $('#other').innerHTML = gaps[view] ? empty(...gaps[view]) : '';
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
    inspected = agent;
    state.pin = id ? inspect(state.frame, id) : null;
    render();
    table.scrollTop = cards.scrollTop = 0;
  }
  session.onchange = () => select(session.value);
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
  cards.onclick = e => {
    inspectAgent(e);
    const row = e.target.closest('[data-run]');
    if (row && !row.disabled) select(state.pin ? '' : row.dataset.run);
  };
  for (const button of $$('[data-view],[data-open]')) {
    button.onclick = () => {
      view = button.dataset.view || button.dataset.open;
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
  query.oninput = () => { renderTasks(); table.scrollTop = 0; };
  for (const button of $$('[data-filter]')) {
    button.onclick = () => {
      filter = button.dataset.filter;
      query.oninput();
    };
  }

  async function post(path, signal) {
    const response = await fetch(path, {
      method:'POST', mode:'same-origin', credentials:'omit', cache:'no-store', redirect:'error',
      referrerPolicy:'same-origin', headers:{Authorization:'Bearer ' + key}, signal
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

  project.onchange = () => {
    inspected = null;
    state = observe({}, unavailable);
    query.value = updated = problem = '';
    table.scrollTop = cards.scrollTop = 0;
    filter = 'all';
    if (loading || document.hidden) render();
    load();
  };
  refresh.onclick = () => { if (!loading) load(); };
  $('#stop').onclick = () => $('#shutdown').showModal();
  $('#confirmStop').onclick = async () => {
    if (loading || stopped) return;
    loading = true;
    render(true);
    project.disabled = true;
    const stop = new AbortController();
    const timeout = setTimeout(() => stop.abort(), 10000);
    try {
      await post('/stop', stop.signal);
      stopped = true;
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
      pending = false;
      request?.abort();
    } else if (project.disabled && !loading && key && !stopped) load();
  }
  document.addEventListener('visibilitychange', visibility);
  if (!key) problem = 'Откройте приватную ссылку, которую напечатал локальный монитор.';
  if (!key || document.hidden) render();
  visibility();
}

if (typeof module !== 'undefined') module.exports = {observe, inspect};
else boot();
