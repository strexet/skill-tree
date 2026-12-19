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
  server:'M3 4h18v6H3zM3 14h18v6H3zM7 7h.5M7 17h.5',
  web:'M4 3h16q2 0 2 2v14q0 2-2 2H4q-2 0-2-2V5q0-2 2-2M3 9h18M6 6h.1M9 6h.1',
  phone:'M7 2h10q2 0 2 2v16q0 2-2 2H7q-2 0-2-2V4q0-2 2-2M10 18h4',
  check:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M7 12l3 3 7-7',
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

// Publication can change the version without changing the displayed data.
// Host teams and assignments can also change independently of the queue.
function samePanels(previous, next) {
  const content = ({version, ...data}) => JSON.stringify(data);
  return previous.status === 'current' && next.status === 'current' &&
    content(previous) === content(next);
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

  const presets = [];
  let mapSize = false;
  for (const split of $$('.split')) {
    const axis = split.dataset.axis, horizontal = axis === 'wide';
    const [min, max] = horizontal ? [35, 74] : [33, 72];
    const initial = () => horizontal ? (mapSize ? 67 : 66) : (mapSize ? 65 : 60);
    let custom = false;
    function size(number, changed = true) {
      custom = changed;
      const percent = Math.max(min, Math.min(max, Math.round(number)));
      desk.style.setProperty('--' + axis, percent + '%');
      split.setAttribute('aria-valuenow', percent);
    }
    split.setAttribute('aria-valuemin', min);
    split.setAttribute('aria-valuemax', max);
    split.ondblclick = () => size(initial(), false);
    presets.push(() => { if (!custom) split.ondblclick(); });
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
    split.ondblclick();
  }
  $('#reset').onclick = () => {
    order = [...panels];
    zoom = null;
    $$('.split').forEach(split => split.ondblclick());
    layout();
  };
  function changeView(next, reveal = false) {
    if (reveal) zoom = null;
    view = next;
    layout();
  }
  changeView.map = enabled => {
    if (mapSize === enabled) return;
    mapSize = enabled;
    presets.forEach(apply => apply());
  };
  return changeView;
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

// The approved offline map supplies the geometry and artwork. Only the snapshot
// supplies the tree. Host children have no workflow identity or task attribution.
const faces = [
  'M7 9 4 5m13 4 3-4M7 13h2v3H7zm8 0h2v3h-2z',
  'M12 8V5m-1-2h2v2h-2zm-4 11 2-2 2 2m4 0 2-2 2 2',
  'M5 8 6 4l4 4m4 0 4-4 1 4M7 13h2v3H7zm8 0h2v3h-2z',
  'M9 8V5h6V3m-7 11h.3m7.7 0h.3M10 17h4',
  'M8 8V5h8v3M6 14h4m4 0h4'
];
function avatar(index) {
  return `<span class="avatar"><svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor"
    stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round">
    <rect x="3.5" y="8" width="17" height="12" rx="4" fill="currentColor" fill-opacity=".09"/>
    <path d="M1 12v4m22-4v4${faces[index % faces.length]}"/></svg></span>`;
}
function badge(host) {
  const name = providers.has(host.provider) ? host.provider : 'help';
  return `<span class="provider" data-host="${name}">${icon(name)}${esc(provider(host))}</span>`;
}
function rootCard(attrs, name, subtitle, text, count) {
  return `<button ${attrs}><i class="port"></i>
    <span class="mapHead"><span class="emblem">${icon('tree')}</span>
      <span><strong>${esc(name)}</strong><small>${esc(subtitle)}</small></span></span>
    <span class="quote">${esc(text)}</span>
    <span class="foot">${esc(count)}${icon('arrow')}</span></button>`;
}

function areaIcon(area) {
  const name = area.toLowerCase().split(/[ _-]/);
  if (name.includes('api') || name.includes('server')) return icon('server');
  if (name.includes('web')) return icon('web');
  if (name.includes('mobile')) return icon('phone');
  return icon(name.includes('qa') ? 'check' : 'layers');
}

function workMap(root, nodes, {compact, inspected, overview}, info = '') {
  const signals = {working:'В работе', supervising:'Контроль', waiting:'Ждут ответа',
    idle:'Ожидают', done:'Готово', quiet:'Без активности', unknown:'Нет данных'};
  const indicators = {
    working:'<i class="spin"></i>', waiting:icon('help'), supervising:icon('branch'),
    idle:'<i class="sleep">z<sup>z</sup></i>', done:icon('check')
  };
  const counts = new Map();
  function lane(node, parent, tint) {
    const {agent, status, label, title, area, children} = node;
    if (!agent) return `<li class="family"><div class="lane pendingLane tone${tint}">
      <i class="port"></i><b>${esc(area)}</b>${esc(title)}<span>${esc(label)}</span></div></li>`;
    const chosen = inspected === agent.key;
    counts.set(status, (counts.get(status) || 0) + 1);
    if (chosen) info += node.inspection;
    return `<li class="family tone${tint}">
      <button class="lane agent ${status}${parent ? ' child' : ''}${chosen ? ' chosen' : ''}"
          data-agent="${esc(agent.key)}" aria-pressed="${chosen}">
        <i class="port"></i>${avatar(parent ? 3 : tint === 3 ? 4 : tint)}
        <span class="name"><b>${esc(agent.name)}</b>${badge(agent)}</span>
        <span class="state"><span aria-hidden="true">${indicators[status] || ''}</span>${esc(label)}</span>
        <span class="job">${esc(title)}</span>
        <span class="bottom">${area ? `<span class="project">${areaIcon(area)}${esc(area)}</span>` : ''}
          ${parent ? `<span>↳ от ${esc(parent.name)}</span>` : ''}</span>
      </button>${children.length ? `<ul class="branch">${children.map(c => lane(c, agent, tint)).join('')}</ul>` : ''}</li>`;
  }
  const lines = nodes.map((node, i) => lane(node, null, i % 4)).join('');
  const legend = Object.entries(signals).filter(([key]) => counts.has(key))
    .map(([key, text]) => `<span class="signal ${key}">${text} · ${counts.get(key)}</span>`).join('');
  const extra = nodes.length ? '' : '<li class="family"><div class="lane pendingLane"><i class="port"></i>Назначений пока нет</div></li>';
  return `<div class="workMap${compact ? ' flat' : ''}">
    <div class="mapCanvas">${compact ? '' : '<svg class="wires" aria-hidden="true"></svg>'}
      ${root}<ul class="lanes">${lines || extra}</ul></div>${info}
    ${legend || overview ? `<div class="mapLegend">${legend}${overview ?
      `<button class="link" data-team>Все агенты ${icon('arrow')}</button>` : ''}</div>` : ''}</div>`;
}

function hostTeam(chat, options) {
  const {overview} = options;
  const name = chat.name === 'Чат без названия' ? 'Чат · ' + chat.key.slice(0, 6) : chat.name;
  const key = esc(chat.key);
  const title = esc(provider(chat));
  const attr = overview ? '' : ` data-chat-team="${key}" tabindex="-1"`;
  if (!chat.count) return `<article class="hostTeam"${attr}>
    <div class="chat" data-host="${esc(chat.provider)}">${chatIdentity(chat)}</div>
    <p>Нет подтверждённых субагентов в этом чате.</p></article>`;
  const root = rootCard(`class="director" data-host-root="${key}" title="${overview ? 'Посмотреть агентов чата' : 'К обзору проекта'}"`, provider(chat),
    chat.waiting ? 'Чат · Ожидает' : 'Чат · В работе', name, 'Агентов · ' + chat.count);
  const states = {working:['working','В работе'], idle:['idle','Ожидает'],
    finished:['done','Готово'], unconfirmed:['unknown','Нет данных']};
  function children(list, path, parent) {
    return list.map((a, i) => {
      // A host node is addressable only inside this snapshot. Never use this for log queries.
      const id = path + '.' + i;
      const [status, label] = states[a.state];
      return {agent:{name:a.name, key:id, provider:chat.provider}, status, label,
        title:parent ? 'Вложенный агент' : 'Субагент', children:children(a.children, id, a.name),
        inspection:`<div class="inspection" role="status">${icon('bot')}<strong>${esc(a.name)}</strong>
          ${title} · ${esc(name)} · ${label}${parent ? ' · от ' + esc(parent) : ''}
          <span>Связь с задачей не подтверждена.</span></div>`};
    });
  }
  return `<article class="hostTeam"${attr}>${workMap(root, children(chat.agents, 'host.' + chat.key), options)}</article>`;
}

function sessionMap(run, tasks, options) {
  const {live, overview, pinned, current} = options;
  const titles = new Map(tasks.map(t => [t.id, t.title]));
  const tag = current && providers.has(run.provider) ? run.provider : 'branch';
  const identity = esc(run.id + (live ? ' · ' + provider(run) : ''));
  const attr = overview ? `class="director run single" data-run="${esc(run.id)}" data-provider="${tag}"
    aria-pressed="${pinned}" title="${identity} · ${pinned ? 'Ко всем сессиям' : 'Показать задачи сессии'}"` :
    `class="director" data-target="${esc(run.id)}" title="${identity} · Открыть сессию"`;
  const phase = !live ? 'Последний снимок' : run.objective ? 'Входящий запрос' : 'Цель недоступна';
  const root = rootCard(attr + (current ? '' : ' disabled'), 'Director', phase, run.objective || ref(run.id),
    tasks.length ? 'Задач · ' + tasks.length : run.objective ? 'Запрос получен' : 'Нет задач');
  const notes = [];
  const nodes = run.work.flatMap(work => {
    const children = new Map();
    for (const agent of work.agents) {
      if (!children.has(agent.parent)) children.set(agent.parent, []);
      children.get(agent.parent).push(agent);
    }
    const task = id => titles.get(id) || ref(id);
    const assigned = work.tasks.filter(id => id !== work.target).map(task);
    const waits = live ? work.waits.map(w => reasons[w]).join(' · ') : '';
    const shown = waits === reasons.question && work.agents.some(a => a.status === 'waiting');
    const note = [!shown && waits, work.incomplete && 'Связь не подтверждена'].filter(Boolean).join(' · ');
    if (assigned.length || note && work.agents.length) {
      notes.push(`<div class="area">${icon('layers')}<b>${esc(work.area)}</b>
        ${assigned.map(t => `<span>${esc(t)}</span>`).join('')}<em>${esc(note)}</em></div>`);
    }
    function branch(parent) {
      return (children.get(parent) || []).map(a => {
        const control = a.role === 'supervisor' && children.has(a.key) &&
          (a.status === 'running' || a.status === 'picked' && children.get(a.key).some(c => c.status === 'running'));
        const status = !live ? 'quiet' : control ? 'supervising' : a.status === 'running' ? 'working' :
          ({waiting:'waiting', idle:'idle', completed:'done', unverified:'unknown'})[a.status] || 'quiet';
        const label = !live ? 'Снимок' : status === 'supervising' ? 'Контроль' :
          status === 'waiting' && work.waits.includes('question') ? 'Ждёт ответа' :
          status === 'idle' ? 'Ожидает' : status === 'done' ? 'Готово' : workStates[a.status];
        const title = work.target ? task(work.target) : 'Задача не подтверждена';
        return {agent:live ? a : {...a, provider:null}, status, label, area:work.area,
          title, children:branch(a.key), inspection:`<div class="inspection" role="status">${icon('bot')}
          <strong>${esc(a.name)}</strong>${a.role === 'supervisor' ? 'Координатор' : 'Исполнитель'}
          · ${esc(live ? provider(a) : 'Последний снимок')} · ${esc(live ? workStates[a.status] : label)}
          <span>${esc(title)}</span><code>${esc(work.child || '')}</code>
          <span>Director · ${live ? badge(run) : 'Последний снимок'} <code>${esc(ref(run.id))}</code></span>
          ${live ? `<button class="link" data-log-agent="${esc(a.key)}" data-owner="${esc(run.id)}">События агента</button>
            ${work.target ? `<button class="link" data-log-task="${esc(work.target)}">События задачи</button>` : ''}` : ''}</div>`};
      });
    }
    const roots = branch(null);
    return roots.length ? roots : [{area:work.area, title:work.target ? task(work.target) : '', label:note || 'Назначений пока нет'}];
  });
  return workMap(root, nodes, options, notes.join(''));
}

// Include the mobile elbow and 3px for the moving cap. A horizontal path
// alone has a zero-height bounding box in some browsers.
function flowBounds(x, y, a, b, mid) {
  const left = Math.min(x, a, mid), top = Math.min(y, b);
  return {x:left - 3, y:top - 3, width:Math.max(x, a, mid) - left + 6, height:Math.abs(y - b) + 6};
}

// Measure actual ports after wrapping, panel resize and text zoom. No animation
// frame loop: CSS moves the highlights, geometry changes only with layout.
function connect(canvas) {
  const wires = canvas.querySelector('.wires');
  if (!wires || !canvas.offsetWidth) return;
  const base = canvas.getBoundingClientRect();
  const point = port => {
    const rect = port.getBoundingClientRect();
    return [rect.left - base.left + rect.width / 2, rect.top - base.top + rect.height / 2];
  };
  const [x,y] = point(canvas.querySelector('.director .port'));
  const mobile = getComputedStyle(canvas).display === 'block';
  const lines = document.createDocumentFragment();
  for (const [i, port] of canvas.querySelectorAll('.lane:not(.child) .port').entries()) {
    const [a,b] = point(port);
    const mid = mobile ? x - 15 : (a + x) / 2;
    const sign = Math.sign(b - y);
    const r = Math.min(13, Math.abs(b - y) / 2, Math.abs(a - mid) * .75);
    const curve = mobile ?
      `M${x} ${y} H${mid+10} q-10 0 -10 10 V${b-10} q0 10 10 10 H${a}` :
      `M${x} ${y} H${mid-r} q${r} 0 ${r} ${r*sign} V${b-r*sign} q0 ${r*sign} ${r} ${r*sign} H${a}`;
    const line = document.createElementNS(wires.namespaceURI, 'path');
    line.setAttribute('d', curve);
    line.setAttribute('stroke', getComputedStyle(port).backgroundColor);
    lines.append(line);
    if (port.closest('.working,.supervising')) {
      const flow = line.cloneNode();
      flow.classList.add('flow');
      flow.style.animationDelay = -i * .6 + 's';
      lines.append(flow);
      const bounds = document.createElementNS(wires.namespaceURI, 'rect');
      bounds.setAttribute('fill', 'none');
      for (const [key, value] of Object.entries(flowBounds(x, y, a, b, mid))) bounds.setAttribute(key, value);
      lines.append(bounds);
    } else line.setAttribute('stroke-dasharray', '4 5');
    line.setAttribute('opacity', port.closest('.family').querySelector('.chosen') ? '1' : '.49');
  }
  wires.replaceChildren(lines);
}

const linkMarks = new WeakMap();
const linkClock = new WeakMap();

// A link may cross the panel while both cards are outside it. Pause only
// when the entire stroke is clipped. Rejoin the map's phase on return.
function linkVisibility(path, visible) {
  if (path.classList.contains('clipped') === !visible) return;
  path.classList.toggle('clipped', !visible);
  const marks = linkMarks.get(path);
  if (!visible) {
    for (const motion of marks || []) motion.pause();
    return;
  }
  const clock = linkClock.get(path.closest('.mapCanvas'));
  if (!clock || document.hidden) return;
  const start = marks ? clock.marks : clock.svg;
  for (const motion of marks || path.getAnimations()) {
    motion.currentTime = document.timeline.currentTime - start;
    if (marks) motion.play();
  }
}

// Match the 3px dash, round caps, 118px spacing and 236px travel in four
// seconds. Short links can move small composited marks instead of repainting
// an SVG on every frame. Bound both the sampling work and the layer count.
function highlights(canvas, reduced) {
  for (const mark of canvas.querySelectorAll('.highlight')) {
    for (const motion of mark.getAnimations()) motion.cancel();
    mark.remove();
  }
  const paths = canvas.querySelectorAll('path.flow');
  for (const path of paths) linkMarks.delete(path);
  if (!canvas.classList.contains('onScreen') || reduced) {
    linkClock.delete(canvas);
    return;
  }
  // CSS pauses during a hidden tab. Composited marks are recreated on return.
  const now = document.timeline.currentTime;
  const clock = linkClock.get(canvas);
  if (document.hidden) {
    if (clock && clock.hidden == null) clock.hidden = now;
    return;
  }
  const svg = clock?.hidden == null ? now : clock.svg + now - clock.hidden;
  linkClock.set(canvas, {svg, marks:now});
  if (paths.length > 4 || !Element.prototype.animate) return;
  for (const path of paths) {
    const length = path.getTotalLength();
    if (!length || length > 236) continue;
    const points = [];
    for (let d = 0; d < length; d += 2) {
      const p = path.getPointAtLength(d), q = path.getPointAtLength(d + 1);
      const angle = Math.atan2(q.y - p.y, q.x - p.x);
      points.push({d, transform:`translate(${p.x - 2.325}px,${p.y - .825}px) rotate(${angle}rad)`});
    }
    const last = path.getPointAtLength(length);
    points.push({d:length, transform:`translate(${last.x - 2.325}px,${last.y - .825}px)`});
    const marks = [];
    linkMarks.set(path, marks);
    for (let start = -234.5; start < length; start += 118) {
      const frames = points.map(({d, transform}) => ({offset:(d - start) / 236, transform, opacity:1}))
        .filter(f => f.offset >= 0 && f.offset <= 1);
      if (!frames.length) continue;
      const mark = document.createElement('span');
      mark.className = 'highlight';
      mark.setAttribute('aria-hidden','true');
      mark.style.backgroundColor = path.getAttribute('stroke');
      canvas.append(mark);
      if (start < 0) frames.unshift({...frames[0],offset:0,opacity:0}, {...frames[0],opacity:0});
      else frames[0].offset = 0;
      if (start + 236 > length) frames.push({...frames.at(-1),opacity:0}, {...frames.at(-1),offset:1,opacity:0});
      else frames.at(-1).offset = 1;
      const motion = mark.animate(frames, {id:'travel', duration:4000, iterations:Infinity,
        delay:parseFloat(path.style.animationDelay) * 1000});
      if (path.classList.contains('clipped')) motion.pause();
      marks.push(motion);
    }
    path.classList.add('composite');
  }
}

function mapRenderer(panel) {
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  function update() {
    for (const canvas of panel.querySelectorAll('.mapCanvas')) highlights(canvas, reduced.matches);
  }
  reduced.addEventListener('change', update);
  document.addEventListener('visibilitychange', update);
  const visibility = new IntersectionObserver(entries => {
    for (const {target, isIntersecting} of entries) {
      if (!target.isConnected) continue;
      if (target.matches('.wires rect')) {
        linkVisibility(target.previousElementSibling, isIntersecting);
        continue;
      }
      target.classList.toggle('onScreen', isIntersecting);
      if (target.matches('.mapCanvas')) highlights(target, reduced.matches);
    }
  });
  const sizes = new ResizeObserver(entries => {
    const canvases = new Set(entries.map(e => e.target.closest('.mapCanvas')));
    for (const canvas of canvases) if (canvas?.isConnected) {
      for (const bounds of canvas.querySelectorAll('.wires rect')) visibility.unobserve(bounds);
      connect(canvas);
      for (const bounds of canvas.querySelectorAll('.wires rect')) visibility.observe(bounds);
      highlights(canvas, reduced.matches);
    }
  });
  let last;
  return html => {
    if (last === html) return;
    sizes.disconnect();
    visibility.disconnect();
    for (const canvas of panel.querySelectorAll('.mapCanvas')) highlights(canvas, true);
    last = html;
    if (html === null) return; // The journal now owns this panel.
    panel.innerHTML = html;
    for (const canvas of panel.querySelectorAll('.mapCanvas')) {
      visibility.observe(canvas);
      if (canvas.querySelector('.wires')) {
        sizes.observe(canvas);
        for (const card of canvas.querySelectorAll('.director,.lane')) sizes.observe(card);
      }
      // Observe stationary wrappers so the animation itself cannot trigger observation.
      for (const part of canvas.querySelectorAll('.working,.idle,.working .avatar,.working .state,.idle .state')) {
        visibility.observe(part);
      }
    }
  };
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
  const writeCards = mapRenderer(cards), writeTeams = mapRenderer($('#other'));
  const activity = new IntersectionObserver(entries => {
    for (const e of entries) e.target.classList.toggle('onScreen', e.isIntersecting);
  });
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
      activity.disconnect();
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
    activity.disconnect();
    for (const spin of table.querySelectorAll('.spin')) activity.observe(spin);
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
    const chatMaps = showChats ? chats.filter(c => c.count) : [];
    const detailed = list.length === 1 && !!list[0].work;
    const mapped = detailed || chatMaps.length > 0;
    if (view === 'overview') layout.map(mapped);
    cards.classList.toggle('detailed', mapped);
    const agents = view === 'agents' && (teams.length || chats.length);
    const other = $('#other');
    other.classList.toggle('teams', !!agents);
    const modePicker = $('#mode');
    $('#teamTools').hidden = !agents;
    if (agents && !$('#teamTools').contains(modePicker)) $('#teamTools').append(modePicker);
    if (!agents && $('#teamTools').contains(modePicker)) $('#runs .expand').before(modePicker);
    modePicker.hidden = !agents && !mapped && (!multiple || !!pin);
    const mapMode = mapped || agents;
    const first = modePicker.querySelector('[data-mode=cards]');
    const labelText = mapMode ? 'Схема' : 'Карточки';
    if (first.textContent !== labelText) first.innerHTML = icon(mapMode ? 'branch' : 'grid') + labelText;
    if (!current || inspected && !inspected.startsWith('host.') &&
        ![...list, ...teams].some(r => agentsOf(r).some(a => a.key === inspected))) inspected = null;
    const options = {current, live:current, inspected, compact:mode === 'list', overview:false};
    const gaps = current && view === 'agents' ? chatGaps(frame).join('　 /　 ') : '';
    if (agents) {
      const warning = gaps ? `<p class="hostGap">${esc(gaps)}</p>` : '';
      writeTeams(warning + chats.map(chat => hostTeam(chat, options)).join('') +
        teams.map(r => `<article>${sessionMap(r, byRun.get(r.id), options)}</article>`).join(''));
    } else if (view === 'agents') {
      writeTeams(current && frame.chatSources ?
        empty('bot', noTeam[1], gaps || 'Активных чатов с подтверждёнными данными нет. Для команд директора нужны --director и --run.') :
        empty(...noTeam));
    } else writeTeams(log.active() ? null : '');
    const single = list.length === 1;
    const label = r => current ? provider(r) : 'Последний снимок';
    $('.sessions').hidden = !multiple || view !== 'overview';
    session.disabled = !current;
    session.replaceChildren(new Option(`Все сессии · ${frame.runs.length}`, ''));
    for (const r of frame.runs) session.add(new Option(`${label(r)} · ${ref(r.id)}`, r.id));
    if (pin?.retired) session.add(new Option('Снимок · ' + short(pin.run.id), pin.run.id));
    session.value = pin?.run.id || '';
    $('#back').hidden = !pin || view !== 'overview';
    cards.classList.toggle('compact', !single && mode === 'list');
    $('#runTitle span').textContent = pin?.retired ? 'Последний снимок сессии' : mapped ? 'Карта работы' :
      showChats ? `Чаты проекта · ${chats.length}` :
      single ? 'Сессия проекта' : 'Сессии проекта';
    $('#runFoot').textContent = !frame.version ? 'Ожидание данных' : pin?.retired ?
      'Сессии больше нет среди активных. Показаны последние известные задачи.' :
      pin ? 'Показаны только задачи выбранной сессии' :
      showChats ? `Чаты · ${chats.length}   /   Запуски Skill Tree · ${list.length}   /   Чат не всегда связан с задачей` :
      'Открытые сессии · ' + list.length + (list.length && current ? '     /     Выберите сессию для просмотра задач' : '');
    $('#runFoot').hidden = mapped && !pin?.retired && (!showChats || !list.length);
    if (view !== 'overview') return writeCards('');
    const maps = chatMaps.map(chat => hostTeam(chat, {...options, overview:true})).join('');
    if (!list.length) {
      writeCards(maps || (!frame.version ? missing() :
        showChats ? empty('branch', 'Нет открытых запусков Skill Tree', 'Чаты могут работать без запуска задачи из очереди.') :
        empty('branch', 'Нет открытых сессий', 'Когда начнётся работа, обновите снимок проекта.')));
      return;
    }
    writeCards(maps + list.map(r => {
      const tasks = pin ? pin.tasks : byRun.get(r.id);
      const live = current && !pin?.retired;
      if (detailed) return sessionMap(r, tasks, {...options, overview:true, live, pinned:!!pin});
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
      </button>`;
    }).join(''));
  }

  function render(keepPanels = false) {
    const {frame, pin} = state;
    const reuse = keepPanels && frame.version;
    const focused = document.activeElement;
    const scroll = !reuse && $$('.contents').map(el => [el, el.scrollTop, el.scrollLeft]);
    const status = stopped ? 'stopped' : loading ? 'loading' : frame.status;
    document.body.dataset.status = status;
    document.body.dataset.version = frame.version || '';
    $('#fresh').textContent = {loading:'Загрузка…', current:'Снимок в ' + updated,
      stale:'Данные устарели', unavailable:'Нет связи', stopped:'Остановлен'}[status];
    $('.refreshTools').classList.toggle('loading', loading);
    refresh.disabled = stopped || !key;
    refresh.setAttribute('aria-disabled', loading || refresh.disabled);
    $('#stop').disabled = stopped || !key || loading;
    refresh.querySelector('span').textContent = ['unavailable','stale'].includes(status) ? 'Повторить' : 'Обновить';
    $('#notice').textContent = problem;
    $('#notice').hidden = !problem;
    if (reuse) return;
    document.body.dataset.view = view;
    $('#heading').textContent = view === 'overview' && pin ? ref(pin.run.id) : names[view];
    $('#total').hidden = !frame.version;
    $('#total').textContent = frame.tasks.length;
    $('#source').textContent = project.disabled ? '' : project.selectedOptions[0].textContent;
    layout(view);
    if (log.active() && !['events','history'].includes(view)) log.reset();
    if (!log.active() && ['events','history'].includes(view)) log.choose(view);
    $('#sessionLog').hidden = view !== 'overview' || !pin || pin.retired || frame.status !== 'current';
    $('#other').hidden = view !== 'agents' && !log.active();
    if (log.active()) writeTeams(null);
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
    const host = e.target.closest('[data-host-root]');
    if (host) {
      state.pin = null;
      layout('overview', true);
      $('nav [data-view="overview"]').click();
      const target = $$('#cards [data-host-root]').find(el => el.dataset.hostRoot === host.dataset.hostRoot);
      target?.focus();
      target?.scrollIntoView({block:'nearest'});
      return;
    }
    const link = e.target.closest('[data-target]');
    if (!link) return inspectAgent(e);
    view = 'overview';
    layout(view, true);
    select(link.dataset.target, inspected);
  };
  $('#chatPanel').onclick = e => {
    const button = e.target.closest('[data-chat]');
    if (!button) return;
    showTeam(button.dataset.chat);
  };
  function showTeam(id) {
    $('nav [data-view="agents"]').click();
    const card = $$('[data-chat-team]').find(el => el.dataset.chatTeam === id);
    card?.focus();
    card?.scrollIntoView({block:'nearest'});
  }
  cards.onclick = e => {
    const host = e.target.closest('[data-host-root],[data-team]');
    if (host) {
      const root = host.closest('.workMap').querySelector('.director');
      if (root.dataset.hostRoot) return showTeam(root.dataset.hostRoot);
      $('nav [data-view="agents"]').click();
      const target = $$('#other [data-target]').find(el => el.dataset.target === root.dataset.run);
      target?.focus();
      target?.scrollIntoView({block:'nearest'});
      return;
    }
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
    let reuse = false;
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
      // Host child paths are positional and valid for this snapshot only.
      // The journal has its own reads and cancellation state.
      const hostSelection = inspected?.startsWith('host.');
      const equivalent = !hostSelection && !log.active() && samePanels(state.frame, frame);
      if (hostSelection) inspected = null;
      state = observe(state, frame);
      if (!equivalent && frame.status === 'current' && chosen.size) {
        const ids = new Set(frame.tasks.map(t => t.id));
        for (const id of chosen) if (!ids.has(id)) chosen.delete(id);
      }
      if (frame.status === 'current') {
        updated = new Date().toLocaleTimeString('ru-RU');
        problem = '';
      } else {
        problem = 'Не удалось прочитать изменения. Показан последний доступный снимок.';
      }
      reuse = equivalent;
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
      render(reuse);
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

if (typeof module !== 'undefined') module.exports = {observe, inspect, groups, destination, sessionMap, hostTeam, samePanels, flowBounds};
else boot();
