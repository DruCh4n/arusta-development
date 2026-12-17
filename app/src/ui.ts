import { GUIDES } from './guides';

export const esc = (v: unknown): string =>
  String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!);

const P: Record<string, string> = {
  home: '<path d="M3 11l9-8 9 8"/><path d="M5 10v10h14V10"/>',
  calendar: '<rect x="3" y="4" width="18" height="17" rx="2"/><path d="M3 9h18M8 2v4M16 2v4"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
  flag: '<path d="M4 22V4M4 4h13l-2 4 2 4H4"/>',
  edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 013 3L7 19l-4 1 1-4z"/>',
  store: '<path d="M3 9l1-5h16l1 5"/><path d="M4 9v11h16V9"/><path d="M9 20v-6h6v6"/>',
  layers: '<path d="M12 2l10 6-10 6L2 8z"/><path d="M2 16l10 6 10-6"/>',
  users: '<circle cx="9" cy="8" r="4"/><path d="M2 21c0-4 3-6 7-6s7 2 7 6"/><path d="M17 4a4 4 0 010 8M22 21c0-3-2-5-4-6"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M17 6l3 3"/>',
  shield: '<path d="M12 2l8 4v6c0 5-4 9-8 10-4-1-8-5-8-10V6z"/>',
  history: '<path d="M3 12a9 9 0 109-9 9 9 0 00-7 3.5"/><path d="M3 3v5h5M12 7v5l4 2"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 16v-5M12 8h.01"/>',
  x: '<path d="M18 6L6 18M6 6l12 12"/>',
  check: '<path d="M20 6L9 17l-5-5"/>',
  left: '<path d="M15 18l-6-6 6-6"/>',
  right: '<path d="M9 18l6-6-6-6"/>',
  lock: '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 018 0v4"/>',
  unlock: '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 017-2.6"/>',
  copy: '<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 012-2h10"/>',
  download: '<path d="M12 3v12M7 10l5 5 5-5M4 21h16"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  camera: '<path d="M4 7h3l2-3h6l2 3h3a1 1 0 011 1v11a1 1 0 01-1 1H4a1 1 0 01-1-1V8a1 1 0 011-1z"/><circle cx="12" cy="13" r="4"/>',
  pin: '<path d="M12 22s7-7 7-12a7 7 0 00-14 0c0 5 7 12 7 12z"/><circle cx="12" cy="10" r="2.5"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 4-7 8-7s8 3 8 7"/>',
  logout: '<path d="M15 3h4a2 2 0 012 2v14a2 2 0 01-2 2h-4M10 17l5-5-5-5M15 12H3"/>',
  phone: '<rect x="6" y="2" width="12" height="20" rx="3"/><path d="M11 18h2"/>',
  monitor: '<rect x="2" y="4" width="20" height="13" rx="2"/><path d="M8 21h8M12 17v4"/>',
  refresh: '<path d="M21 12a9 9 0 11-3-6.7L21 8"/><path d="M21 3v5h-5"/>',
  menu: '<path d="M3 6h18M3 12h18M3 18h18"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  receipt: '<path d="M5 2h14v20l-3-2-2 2-2-2-2 2-2-2-3 2z"/><path d="M9 7h6M9 11h6M9 15h4"/>',
  tag: '<path d="M20 12l-8 8-9-9V3h8z"/><circle cx="7.5" cy="7.5" r="1.5"/>',
  tree: '<rect x="9" y="2" width="6" height="5" rx="1"/><rect x="2" y="17" width="6" height="5" rx="1"/><rect x="16" y="17" width="6" height="5" rx="1"/><path d="M12 7v5M5 17v-5h14v5"/>',
  inbox: '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.5 5h13L22 12v7a1 1 0 01-1 1H3a1 1 0 01-1-1v-7z"/>',
  trash: '<path d="M3 6h18M8 6V4h8v2M6 6l1 15h10l1-15"/>',
  swap: '<path d="M7 4L3 8l4 4M3 8h14M17 20l4-4-4-4M21 16H7"/>',
  move: '<path d="M5 12h14M13 6l6 6-6 6"/><path d="M3 5v14"/>',
  grid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  star: '<path d="M12 3l2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3 6.5 20.2l1-6.2L3 9.6l6.2-.9z"/>',
  qr: '<rect x="3" y="3" width="7" height="7"/><rect x="14" y="3" width="7" height="7"/><rect x="3" y="14" width="7" height="7"/><path d="M14 14h3v3M21 14v7h-7M17 21v-4"/>',
  wand: '<path d="M15 4V2M15 10V8M11 6h2M17 6h2M5 21L16 10M13 7l4 4"/>',
  bars: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  up: '<path d="M12 19V5M5 12l7-7 7 7"/>',
  alert: '<path d="M12 3l10 18H2z"/><path d="M12 10v5M12 18h.01"/>',
  box: '<path d="M3 7l9-4 9 4v10l-9 4-9-4z"/><path d="M3 7l9 4 9-4M12 11v10"/>',
  door: '<path d="M4 21h16M6 21V3h9v18"/><path d="M15 5l4 1v15M12 12h.01"/>',
  idcard: '<rect x="2" y="5" width="20" height="14" rx="2"/><circle cx="8" cy="11" r="2"/><path d="M5 16c.5-1.5 1.7-2 3-2s2.5.5 3 2M14 10h5M14 14h4"/>',
  cake: '<path d="M4 21h16v-8H4z"/><path d="M4 16c2 1 4 1 4-1 0 2 4 2 4 0 0 2 4 2 4 0 0 2 2 2 4 1M12 13V9M12 6a1.5 1.5 0 01-1-2.5L12 2l1 1.5A1.5 1.5 0 0112 6z"/>',
  mail: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 7l9 6 9-6"/>',
  award: '<circle cx="12" cy="9" r="6"/><path d="M8.5 14L7 22l5-3 5 3-1.5-8"/>',
  trend: '<path d="M3 17l6-6 4 4 8-8"/><path d="M14 7h7v7"/>',
  gauge: '<path d="M3 15a9 9 0 0118 0"/><path d="M12 15l4-5"/><circle cx="12" cy="15" r="1.5"/>',
  file: '<path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/><path d="M14 2v6h6"/>',
};
export const icon = (name: string, cls = 'ic') => `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true">${P[name] ?? ''}</svg>`;

// ── Status pills ────────────────────────────────────────────────────────
const TONE: Record<string, string> = {
  Present: 'ok', Late: 'warn', 'Clocked In': 'info', 'Not in yet': 'warn', Absent: 'bad', Incomplete: 'bad',
  'GPS Issue': 'bad', Scheduled: 'muted', 'Day Off': 'muted', 'On Leave': 'info',
  waiting: 'warn', approved: 'ok', rejected: 'bad', withdrawn: 'muted',
  flagged: 'bad', reviewed: 'ok', pending: 'warn', Waiting: 'warn',
  Active: 'ok', Expired: 'muted', Revoked: 'muted', cancelled: 'muted', Cleared: 'ok', Offboarding: 'warn', 'Pre-offboarding': 'info',
  new: 'info', shortlisted: 'info', interview: 'info', hired: 'ok', invited: 'muted', submitted: 'warn', sent: 'info', signed: 'ok', draft: 'muted', queued: 'warn',
  available: 'ok', assigned: 'info', in_repair: 'warn', lost: 'bad', retired: 'muted', Due: 'warn', Overdue: 'bad',
};
export const pill = (s: string, label = s) => `<span class="pill ${TONE[s] ?? 'muted'}">${esc(label)}</span>`;

// ── Toast ───────────────────────────────────────────────────────────────
export function toast(msg: string, kind: 'ok' | 'bad' = 'ok') {
  let box = document.querySelector<HTMLElement>('.toasts');
  if (!box) {
    box = document.createElement('div');
    box.className = 'toasts';
    box.setAttribute('role', 'status');
    document.body.appendChild(box);
  }
  const t = document.createElement('div');
  t.className = `toast ${kind}`;
  t.innerHTML = `${icon(kind === 'ok' ? 'check' : 'info')}<span>${esc(msg)}</span>`;
  box.appendChild(t);
  setTimeout(() => t.classList.add('out'), kind === 'bad' ? 5200 : 2800);
  setTimeout(() => t.remove(), kind === 'bad' ? 5600 : 3200);
}

// ── Modal ───────────────────────────────────────────────────────────────
export function modal(title: string, body: string, opts: { wide?: boolean; onClose?: () => void } = {}) {
  const wrap = document.createElement('div');
  wrap.className = 'modal-wrap';
  wrap.innerHTML = `<div class="modal ${opts.wide ? 'wide' : ''}" role="dialog" aria-modal="true" aria-label="${esc(title)}">
    <header><h3>${esc(title)}</h3><button class="icon-btn" data-close aria-label="Close">${icon('x')}</button></header>
    <div class="modal-body">${body}</div></div>`;
  const close = () => {
    wrap.remove();
    document.removeEventListener('keydown', onKey);
    opts.onClose?.();
  };
  const onKey = (e: KeyboardEvent) => e.key === 'Escape' && close();
  wrap.addEventListener('click', (e) => {
    const t = e.target as HTMLElement;
    if (t === wrap || t.closest('[data-close]')) close();
  });
  document.addEventListener('keydown', onKey);
  document.body.appendChild(wrap);
  wrap.querySelector<HTMLElement>('input, select, textarea, button:not([data-close])')?.focus();
  return { el: wrap.querySelector<HTMLElement>('.modal')!, close };
}

export function ask(title: string, label: string, opts: { required?: boolean; placeholder?: string; ok?: string } = {}): Promise<string | null> {
  return new Promise((resolve) => {
    let done = false;
    const m = modal(title, `<form class="form"><label>${esc(label)}<textarea rows="3" name="v" placeholder="${esc(opts.placeholder ?? '')}" ${opts.required ? 'required' : ''}></textarea></label>
      <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">${esc(opts.ok ?? 'OK')}</button></div></form>`,
      { onClose: () => !done && resolve(null) });
    m.el.querySelector('form')!.addEventListener('submit', (e) => {
      e.preventDefault();
      done = true;
      resolve((new FormData(e.target as HTMLFormElement).get('v') as string).trim());
      m.close();
    });
  });
}

// ── (i) Page guide ──────────────────────────────────────────────────────
export const guideBtn = (key: string) =>
  GUIDES[key] ? `<button class="icon-btn guide-btn" data-guide="${key}" aria-label="How this page works" title="How this page works">${icon('info')}</button>` : '';

export function openGuide(key: string) {
  const g = GUIDES[key];
  if (!g) return;
  const flow = g.flow
    ? `<h4>Status flow</h4><div class="flow">${g.flow.main.map((s, i) => `${i ? '<span class="arrow">→</span>' : ''}${pill(s)}`).join('')}</div>
       ${g.flow.side?.length ? `<div class="flow side"><span class="muted">Side states:</span> ${g.flow.side.map((s) => pill(s)).join(' ')}</div>` : ''}
       ${g.flow.notes?.length ? `<ul class="notes">${g.flow.notes.map((n) => `<li>${esc(n)}</li>`).join('')}</ul>` : ''}`
    : '';
  modal(g.title, `<div class="guide"><p class="lead">${esc(g.purpose)}</p>
    <h4>How to use it</h4><ol>${g.how.map((h) => `<li>${esc(h)}</li>`).join('')}</ol>
    ${g.rules?.length ? `<h4>Rules</h4><ul>${g.rules.map((r) => `<li>${esc(r)}</li>`).join('')}</ul>` : ''}
    ${flow}</div>`, { wide: true });
}

document.addEventListener('click', (e) => {
  const b = (e.target as HTMLElement).closest<HTMLElement>('[data-guide]');
  if (b) openGuide(b.dataset.guide!);
});

// ── Excel export (same rows as the screen) ──────────────────────────────
export async function exportExcel(fileName: string, sheet: string, rows: Record<string, unknown>[]) {
  if (!rows.length) return toast('Nothing to export.', 'bad');
  const XLSX = await import('xlsx');
  const ws = XLSX.utils.json_to_sheet(rows);
  ws['!cols'] = Object.keys(rows[0]).map((k) => ({ wch: Math.max(k.length, ...rows.map((r) => String(r[k] ?? '').length)) + 2 }));
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(wb, ws, sheet.slice(0, 31));
  XLSX.writeFile(wb, `${fileName}.xlsx`);
}

export const busy = (btn: HTMLButtonElement | null, on: boolean, label?: string) => {
  if (!btn) return;
  if (on) {
    btn.dataset.label = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = `<span class="spin"></span>${label ? esc(label) : ''}`;
  } else {
    btn.disabled = false;
    if (btn.dataset.label) btn.innerHTML = btn.dataset.label;
  }
};

export const empty = (msg: string) => `<div class="empty">${esc(msg)}</div>`;

export function fail(el: HTMLElement, err: unknown) {
  el.innerHTML = `<div class="empty bad">${esc(err instanceof Error ? err.message : String(err))}</div>`;
}

/** Read a simple CSV (comma separated, optional double quotes). Header names are lower-cased. */
export function parseCsv(text: string): Record<string, string>[] {
  const rows = text.split(/\r?\n/).filter((l) => l.trim()).map((line) => {
    const out: string[] = [];
    let cur = '', quoted = false;
    for (let i = 0; i < line.length; i++) {
      const ch = line[i];
      if (ch === '"') { if (quoted && line[i + 1] === '"') { cur += '"'; i++; } else quoted = !quoted; }
      else if (ch === ',' && !quoted) { out.push(cur.trim()); cur = ''; }
      else cur += ch;
    }
    out.push(cur.trim());
    return out;
  });
  if (!rows.length) return [];
  const head = rows[0].map((h) => h.toLowerCase().replace(/\s+/g, '_'));
  return rows.slice(1).map((r) => Object.fromEntries(head.map((h, i) => [h, r[i] ?? ''])));
}

export const ymd = (d: string | null | undefined) => (d ? new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' }).format(new Date(d + 'T00:00:00Z')) : '—');

/** "2y 3m" from a number of days. */
export function span(days: number | null | undefined): string {
  if (days == null) return '—';
  const y = Math.floor(days / 365.25), m = Math.floor((days - y * 365.25) / 30.44);
  return y ? `${y}y ${m}m` : m ? `${m}m` : `${days}d`;
}
