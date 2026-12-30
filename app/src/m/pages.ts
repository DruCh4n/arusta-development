import { PEOPLE_PHONE_PAGES } from './people';
import { sb, q, rpc, uploadImage, signedUrls, wibDate, wibTime, addDays, weekStart, dayLabel, hours, wibDateTime, type Row } from '../supa';
import { esc, icon, pill, toast, fail, empty, modal, busy } from '../ui';
import type { Ctx, Page } from '../web/pages';
import { selfie, locate, shrink, type Fix } from './camera';
import { loadFace, loadFaceSettings, faceSelfie, referenceDescriptor, checkProfilePhoto, type FaceResult } from './face';
import { REQUEST_PAGES } from './requests';
import { changePill } from '../web/scheduling';

const go = (h: string) => (location.hash = h);

/** Live selfie with the face checks against this person's profile photo. */
async function checkedSelfie(host: HTMLElement, ctx: Ctx) {
  const settings = await loadFaceSettings();
  const reference = (async () => {
    const [e] = await q<Row[]>(sb.from('employees').select('profile_photo_path').eq('id', ctx.me.employee_id!));
    return referenceDescriptor(e?.profile_photo_path);
  })();
  return faceSelfie(host, settings, reference);
}
/** Send the result first: the server says whether this punch may go ahead. */
async function faceGate(path: string | null, face: FaceResult): Promise<string | null> {
  if (!path) return null;
  const [v] = await rpc<Row[]>('submit_face_check', { p_selfie: path, p_result: face });
  return v?.allowed ? null : (v?.message ?? 'The face check did not pass.');
}
const refusedCard = (msg: string, retry: string) => `<div class="done-card bad"><div class="tick">${icon('x')}</div><h2>Not saved</h2><p>${esc(msg)}</p>
  <p class="muted small">Still not working? Ask for an Attendance Correction.</p><a class="btn block primary" href="${retry}">Try again</a></div>`;

// ── Home ────────────────────────────────────────────────────────────────
const home: Page = {
  key: 'home', title: 'Home', icon: 'home', section: 'phone', tab: true,
  async render(el, ctx) {
    el.innerHTML = empty('Loading…');
    try {
      const [state] = await rpc<Row[]>('my_clock_state');
      const today = wibDate();
      const [days, emp] = await Promise.all([
        rpc<Row[]>('attendance_days', { p_from: today, p_to: addDays(today, 6), p_include_test: true }),
        q<Row[]>(sb.from('employees').select('profile_photo_path').eq('id', ctx.me.employee_id!)),
      ]);
      const mine = days.filter((d) => d.employee_id === ctx.me.employee_id);
      const t = mine.find((d) => d.work_date === today);
      const [boss, badges] = await Promise.all([rpc<boolean>('i_am_boss'), rpc<Row[]>('my_badges')]);
      const approver = ['admin', 'pt', 'ops_head', 'am'].includes(ctx.me.people_role) || boss;
      const waiting = badges[0] ?? {};
      const nWait = approver ? Number(waiting.leave ?? 0) + Number(waiting.claims ?? 0) : 0;
      el.innerHTML = `${!emp[0]?.profile_photo_path ? `<a class="pcard warn-card" href="#/m/profile">${icon('camera')}<div><b>Set your profile photo</b><small>Every clock-in selfie is checked against it.</small></div></a>` : ''}
        ${waiting.swaps ? `<a class="pcard warn-card" href="#/m/shift">${icon('swap')}<div><b>${waiting.swaps} shift change${waiting.swaps === 1 ? '' : 's'} waiting for you</b><small>A colleague asked you to swap or cover. Tap to answer.</small></div></a>` : ''}
        <div class="pcard hero-card">${clockCard(state, t)}</div>
        <h3 class="psec">Next 7 days</h3>
        <div class="plist">${mine.length ? mine.map((d) => `<div class="prow"><div><b>${esc(dayLabel(d.work_date))}</b><small>${esc(d.store_name ?? '')}</small></div>
          <div class="r"><b>${esc(d.shift_label ?? '')}</b><small>${esc(d.break_label ?? '')}</small></div></div>`).join('') : empty('No shifts this week yet.')}</div>
        <h3 class="psec">More</h3>
        <div class="plist">
          ${approver ? `<a class="prow click" href="#/m/approvals"><div><b>${icon('inbox')} Approvals</b><small>Leave and claims waiting for you</small></div><div class="r"><b class="${nWait ? 'warn-t' : ''}">${nWait || ''}</b></div></a>` : ''}
          <a class="prow click" href="#/m/attendance"><div><b>${icon('list')} My attendance</b><small>Last 30 days and corrections</small></div><div class="r">${icon('right')}</div></a>
          <a class="prow click" href="#/m/data"><div><b>${icon('idcard')} My data</b><small>Details and documents</small></div><div class="r">${icon('right')}</div></a>
          <a class="prow click" href="#/m/assets"><div><b>${icon('box')} Assets</b><small>Company items: take or return</small></div><div class="r">${icon('right')}</div></a>
          <a class="prow click" href="#/m/profile"><div><b>${icon('user')} Profile</b><small>Photo and password</small></div><div class="r">${icon('right')}</div></a>
        </div>
        ${ctx.me.people_role !== 'staff' ? `<a class="pcard" href="#/home">${icon('monitor')}<div><b>Open the web version</b><small>Schedule, review and reports</small></div></a>` : ''}`;
    } catch (e) { fail(el, e); }
  },
};

function clockCard(s: Row | undefined, today: Row | undefined): string {
  if (!s) return `<b>No employee record</b><p class="muted">Ask the People team to link your login.</p>`;
  if (s.next_action === 'leave') {
    return `<small class="muted">Today</small><h2>You’re on leave 🌴</h2>${today ? pill(today.status) : ''}<p class="muted">${esc(today?.leave_type ?? 'Approved leave')}. Clock-in is closed for today.</p><a class="btn block" href="#/m/leave">My leave</a>`;
  }
  if (s.kind === 'ho') {
    return `<small class="muted">Head office</small><h2>${s.next_action === 'out' ? 'You’re clocked in' : 'Ready when you are'}</h2>
      <a class="btn primary big block" href="#/m/clock">${icon('clock')}${s.next_action === 'out' ? 'Clock out' : 'Clock in'}</a>`;
  }
  const status = today ? pill(today.status) : '';
  switch (s.next_action) {
    case 'in': return `<small class="muted">${esc(s.store_name)} · today</small><h2>${esc(s.shift_label)}</h2>${status}<a class="btn primary big block" href="#/m/clock">${icon('clock')}Clock in</a>`;
    case 'out': return `<small class="muted">${esc(s.store_name)}</small><h2>${esc(s.shift_label)}</h2>${status}<a class="btn primary big block" href="#/m/clock">${icon('clock')}Clock out</a><p class="muted small">Clock-out closes 60 minutes after the shift end.</p>`;
    case 'wait_out': return `<small class="muted">${esc(s.store_name)}</small><h2>On shift · ${esc(s.shift_label)}</h2>${status}<p class="muted">Clock-out opens at ${wibTime(s.opens_at)}.</p>`;
    case 'done': return `<small class="muted">${esc(s.store_name)}</small><h2>Shift done ✓</h2>${status}<p class="muted">${esc(s.shift_label)}</p>`;
    case 'leave': return `<small class="muted">Today</small><h2>You’re on leave 🌴</h2>${today ? pill(today.status) : ''}<p class="muted">${esc(today?.leave_type ?? 'Approved leave')}. Clock-in is closed for today.</p><a class="btn block" href="#/m/leave">My leave</a>`;
    case 'missed': return `<h2>Missed your clock-in?</h2><p class="muted">The shift ${esc(s.shift_label)} has ended. Ask for a correction with a photo.</p><a class="btn block" href="#/m/attendance">Request a correction</a>`;
    default: return s.shift_label
      ? `<small class="muted">Next shift</small><h2>${esc(s.shift_label)}</h2><p class="muted">${esc(s.store_name ?? '')} · clock-in opens ${wibTime(s.opens_at)}</p>`
      : `<h2>No upcoming shift</h2><p class="muted">Your schedule will show here.</p>`;
  }
}

// ── Clock in / out ──────────────────────────────────────────────────────
const clock: Page = {
  key: 'clock', title: 'Clock', icon: 'clock', section: 'phone', tab: true,
  async render(el, ctx, params) {
    el.innerHTML = empty('Loading…');
    let fixP: Promise<Fix> | null = null;
    const mcode = (params.get('m') ?? '').toUpperCase();
    if (mcode) return void meetingFlow(el, ctx, mcode);
    try {
      const [s] = await rpc<Row[]>('my_clock_state');
      const ho = s?.kind === 'ho';
      if (!s) return void (el.innerHTML = empty('Your login is not linked to an employee record.'));
      if (!ho && !['in', 'out'].includes(s.next_action)) {
        el.innerHTML = `<div class="pcard hero-card">${clockCard(s, undefined)}</div>`;
        return;
      }
      fixP = locate(); // start GPS early, in parallel
      loadFace().catch(() => undefined); // and the face models
      const action = ho ? s.next_action : s.next_action;
      const verb = action === 'out' ? 'Clock out' : 'Clock in';

      const stepSelfie = async (code: string | null) => {
        el.innerHTML = `<div class="steps"><span class="${ho ? 'hide' : 'done'}">1 Code</span><span class="on">${ho ? '1' : '2'} Selfie</span><span>${ho ? '2' : '3'} Done</span></div><div data-cam></div><p class="muted small center" data-gps>Getting your location…</p>`;
        fixP!.then((f) => {
          const g = el.querySelector('[data-gps]');
          if (g) g.textContent = f.error ? `${f.error} The punch will be reviewed.` : `Location found (±${Math.round(f.accuracy!)} m).`;
        });
        const shot = await checkedSelfie(el.querySelector<HTMLElement>('[data-cam]')!, ctx);
        if (!shot) return toast('No photo taken.', 'bad');
        el.innerHTML = `<div class="center-msg"><span class="spin big"></span><p>Saving your ${verb.toLowerCase()}…</p></div>`;
        try {
          const fix = await fixP!;
          let path: string | null = null;
          try { path = await uploadImage('selfies', ctx.me.user_id, shot.blob); } catch { toast('Selfie upload failed; the punch will be reviewed.', 'bad'); }
          const refused = await faceGate(path, shot.face);
          if (refused) return void (el.innerHTML = refusedCard(refused, ho ? '#/m/clock' : `#/m/clock?c=${code}&r=${Date.now()}`));
          const res = ho
            ? (await rpc<Row[]>('ho_punch', { p_lat: fix.lat, p_lng: fix.lng, p_accuracy: fix.accuracy, p_selfie: path }))[0]
            : (await rpc<Row[]>('clock_punch', { p_code: code, p_lat: fix.lat, p_lng: fix.lng, p_accuracy: fix.accuracy, p_selfie: path }))[0];
          el.innerHTML = `<div class="done-card ${res.gps_flag ? 'warn' : ''}"><div class="tick">${icon(res.gps_flag ? 'info' : 'check')}</div>
            <h2>${res.kind === 'in' ? 'Clocked in' : 'Clocked out'} ${wibTime(res.at)}</h2>
            <p>${esc(res.message ?? `At ${res.place}.`)}</p><p class="muted small">${icon('pin')} ${esc(res.place)}</p>
            <a class="btn block" href="#/m/home">Back to home</a></div>`;
        } catch (e) {
          el.innerHTML = `<div class="done-card bad"><div class="tick">${icon('x')}</div><h2>Not saved</h2><p>${esc((e as Error).message)}</p>
            <a class="btn block" href="#/m/clock">Try again</a></div>`;
        }
      };

      if (ho) return void stepSelfie(null);
      const pre = (params.get('c') ?? '').toUpperCase();
      el.innerHTML = `<div class="steps"><span class="on">1 Code</span><span>2 Selfie</span><span>3 Done</span></div>
        <div class="pcard"><small class="muted">${esc(s.store_name)} · ${esc(s.shift_label)}</small><h2>${verb}</h2>
        <p class="muted">Tap your name on the store screen and scan the QR with your camera, or type the 6-letter code.</p>
        <form data-code class="code-form"><input name="code" inputmode="text" autocapitalize="characters" autocomplete="off" maxlength="6" minlength="6" placeholder="ABC123" value="${esc(pre)}" required aria-label="Store code">
        <button class="btn primary big block">Next</button></form></div>`;
      const form = el.querySelector<HTMLFormElement>('[data-code]')!;
      form.addEventListener('submit', (e) => {
        e.preventDefault();
        stepSelfie(String(new FormData(form).get('code')).trim().toUpperCase());
      });
      if (pre.length === 6) stepSelfie(pre);
    } catch (e) { fail(el, e); }
  },
};

// Meeting mode (Meeting QR): the code came from the Area Manager's screen. Selfie + GPS, no shift needed.
async function meetingFlow(el: HTMLElement, ctx: Ctx, code: string) {
  const fixP = locate();
  el.innerHTML = `<div class="steps"><span class="on">1 Selfie</span><span>2 Done</span></div>
    <div class="pcard"><small class="muted">Meeting · code ${esc(code)}</small><h2>Meeting check-in</h2><p class="muted small">You must be within 200 m of the meeting. Scan again at the end to clock out.</p></div>
    <div data-cam></div><p class="muted small center" data-gps>Getting your location…</p>`;
  fixP.then((f) => { const g = el.querySelector('[data-gps]'); if (g) g.textContent = f.error ? f.error : `Location found (±${Math.round(f.accuracy!)} m).`; });
  const shot = await checkedSelfie(el.querySelector<HTMLElement>('[data-cam]')!, ctx);
  if (!shot) return toast('No photo taken.', 'bad');
  el.innerHTML = `<div class="center-msg"><span class="spin big"></span><p>Saving…</p></div>`;
  try {
    const fix = await fixP;
    let path: string | null = null;
    try { path = await uploadImage('selfies', ctx.me.user_id, shot.blob); } catch { toast('Selfie upload failed; the punch will be reviewed.', 'bad'); }
    const refused = await faceGate(path, shot.face);
    if (refused) return void (el.innerHTML = refusedCard(refused, '#/m/home'));
    const [res] = await rpc<Row[]>('meeting_punch', { p_code: code, p_lat: fix.lat, p_lng: fix.lng, p_accuracy: fix.accuracy, p_selfie: path });
    el.innerHTML = `<div class="done-card"><div class="tick">${icon('check')}</div><h2>${res.kind === 'in' ? 'In the meeting' : 'Clocked out'} ${wibTime(res.at)}</h2>
      <p>${esc(res.message)}</p><p class="muted small">${icon('pin')} ${esc(res.place)}</p><a class="btn block" href="#/m/home">Back to home</a></div>`;
  } catch (e) {
    el.innerHTML = `<div class="done-card bad"><div class="tick">${icon('x')}</div><h2>Not saved</h2><p>${esc((e as Error).message)}</p>
      <p class="muted small">Scan the code on the meeting screen again to retry.</p><a class="btn block" href="#/m/home">Back to home</a></div>`;
  }
}

// ── My Shift ────────────────────────────────────────────────────────────
const shift: Page = {
  key: 'shift', title: 'My Shift', icon: 'calendar', section: 'phone', tab: true,
  render(el, ctx) {
    let week = weekStart(wibDate());
    el.innerHTML = `<div class="wk-nav"><button class="icon-btn" data-d="-7" aria-label="Previous week">${icon('left')}</button><b data-r></b><button class="icon-btn" data-d="7" aria-label="Next week">${icon('right')}</button></div>
      <div data-changes></div><div data-mine></div><h3 class="psec">Store roster</h3><div data-roster></div>`;
    el.querySelectorAll<HTMLButtonElement>('[data-d]').forEach((b) => b.addEventListener('click', () => { week = addDays(week, Number(b.dataset.d)); load(); }));
    async function load() {
      el.querySelector('[data-r]')!.textContent = `${dayLabel(week, { day: 'numeric', month: 'short' })} – ${dayLabel(addDays(week, 6), { day: 'numeric', month: 'short' })}`;
      try {
        const [rows, roster, changes] = await Promise.all([
          rpc<Row[]>('attendance_days', { p_from: week, p_to: addDays(week, 6), p_include_test: true }),
          rpc<Row[]>('my_store_roster', { p_week: week }),
          rpc<Row[]>('shift_changes_list', { p_scope: 'mine' }),
        ]);
        drawChanges(changes);
        const mine = rows.filter((r) => r.employee_id === ctx.me.employee_id);
        const total = mine.reduce((s, r) => s + (r.paid_minutes ?? 0), 0);
        el.querySelector('[data-mine]')!.innerHTML = `<div class="plist">${[...Array(7)].map((_, i) => {
          const d = addDays(week, i);
          const r = mine.find((x) => x.work_date === d);
          return `<div class="prow ${d === wibDate() ? 'today' : ''}"><div><b>${esc(dayLabel(d))}</b><small>${esc(r?.store_name ?? '')}</small></div>
            <div class="r">${r ? `<b>${esc(r.shift_label ?? '')}</b><small>${esc(r.break_label ?? '')}</small>${r.status !== 'Scheduled' && r.status !== 'Day Off' ? pill(r.status) : ''}` : '<small class="muted">—</small>'}
            ${r && r.sched_start && r.status !== 'Day Off' && d > wibDate() ? `<button class="link small" data-change="${d}">${icon('swap')} Change</button>` : ''}</div></div>`;
        }).join('')}</div>${total ? `<p class="muted small">Paid so far this week: ${hours(total)}</p>` : ''}`;
        const days = [...new Set(roster.map((r) => r.work_date))];
        el.querySelector('[data-roster]')!.innerHTML = days.length ? days.map((d) => `<div class="roster-day"><b>${esc(dayLabel(d))}</b>${roster.filter((r) => r.work_date === d && r.label !== 'Off')
          .map((r) => `<div class="${r.is_me ? 'me' : ''}"><span>${esc(r.full_name)}</span><span class="muted">${esc(r.label)}</span></div>`).join('')}</div>`).join('') : empty('No roster yet.');
        el.querySelectorAll<HTMLButtonElement>('[data-change]').forEach((b) => b.addEventListener('click', () => {
          const r = mine.find((x) => x.work_date === b.dataset.change)!;
          changeForm(r, load);
        }));
      } catch (e) { fail(el.querySelector('[data-mine]')!, e); }
    }
    function drawChanges(list: Row[]) {
      const open = list.filter((c) => ['waiting_am', 'waiting_colleague'].includes(c.status) || c.created_at > new Date(Date.now() - 14 * 864e5).toISOString());
      const box = el.querySelector<HTMLElement>('[data-changes]')!;
      box.innerHTML = open.length ? `<h3 class="psec">Shift changes</h3><div class="plist">${open.map((c) => {
        const askMe = c.for_me && c.status === 'waiting_colleague';
        const who = c.is_mine ? c.colleague_name : c.requester_name;
        const what = c.kind === 'swap' ? `Swap: your ${esc(c.is_mine ? c.req_label : c.col_label)} ⇄ ${esc(c.is_mine ? c.col_label : c.req_label)}`
          : c.is_mine ? `${esc(who)} covers your ${esc(c.req_label)}` : `Cover ${esc(who)}’s ${esc(c.req_label)}`;
        return `<div class="prow ${askMe ? 'today' : ''}"><div><b>${esc(dayLabel(c.work_date))} · ${c.is_mine ? `with ${esc(who)}` : `from ${esc(who)}`}</b><small>${what}</small>
          ${c.reason ? `<small>“${esc(c.reason)}”</small>` : ''}${c.am_note && c.status === 'rejected' ? `<small class="note-t">Note: ${esc(c.am_note)}</small>` : ''}</div>
          <div class="r">${changePill(c.status)}
            ${askMe ? `<div class="seg"><button class="btn sm" data-dec="${c.id}">Decline</button><button class="btn sm primary" data-acc="${c.id}">Accept</button></div>` : ''}
            ${c.can_cancel ? `<button class="link small" data-cx="${c.id}">Cancel</button>` : ''}</div></div>`;
      }).join('')}</div>` : '';
      box.querySelectorAll<HTMLButtonElement>('[data-acc],[data-dec]').forEach((b) => b.addEventListener('click', async () => {
        const accept = !!b.dataset.acc;
        if (accept && !confirm('Accept? Your schedule for that day changes straight away.')) return;
        busy(b, true);
        try { await rpc('answer_shift_change', { p_id: b.dataset.acc ?? b.dataset.dec, p_accept: accept, p_note: null }); toast(accept ? 'Accepted. Both schedules are updated.' : 'Declined.'); load(); }
        catch (e) { toast((e as Error).message, 'bad'); busy(b, false); }
      }));
      box.querySelectorAll<HTMLButtonElement>('[data-cx]').forEach((b) => b.addEventListener('click', async () => {
        if (!confirm('Cancel this request?')) return;
        try { await rpc('cancel_shift_change', { p_id: b.dataset.cx }); toast('Cancelled.'); load(); } catch (e) { toast((e as Error).message, 'bad'); }
      }));
    }
    load();
  },
};

// Change Shift: swap with someone working that day, or ask a free colleague to cover.
async function changeForm(r: Row, done: () => void) {
  let cands: Row[] = [];
  try { cands = await rpc<Row[]>('change_candidates', { p_date: r.work_date }); } catch (e) { return toast((e as Error).message, 'bad'); }
  const m = modal(`Change ${dayLabel(r.work_date)}`, `<form class="form">
    <p class="small">Your shift: <b>${esc(r.shift_label)}</b> at ${esc(r.store_name ?? '')}</p>
    <div class="seg"><label class="chk"><input type="radio" name="kind" value="swap" checked> Swap shift</label><label class="chk"><input type="radio" name="kind" value="cover"> Cover my shift</label></div>
    <p class="muted small" data-hint></p>
    <label>Colleague<select name="who" required></select></label>
    <label>Reason<input name="reason" placeholder="Optional"></label>
    <p class="muted small">The area manager decides first, then your colleague accepts or declines on their phone.</p>
    <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Send</button></div></form>`);
  const f = m.el.querySelector('form')!;
  const sync = () => {
    const swap = (f.elements.namedItem('kind') as RadioNodeList).value === 'swap';
    const list = cands.filter((c) => c.working === swap);
    m.el.querySelector('[data-hint]')!.textContent = swap ? 'You trade shifts with a colleague who also works that day.' : 'A colleague who is free that day works your shift, and you are off.';
    (f.elements.namedItem('who') as HTMLSelectElement).innerHTML = list.length
      ? list.map((c) => `<option value="${c.employee_id}">${esc(c.full_name)} · ${esc(c.emp_position)}${swap ? ` · ${esc(c.shift_label)}` : ''}</option>`).join('')
      : `<option value="">${swap ? 'Nobody else works that day' : 'Nobody is free that day'}</option>`;
  };
  f.addEventListener('change', (e) => { if ((e.target as HTMLInputElement).name === 'kind') sync(); });
  sync();
  f.addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(f);
    if (!fd.get('who')) return toast('Pick a colleague.', 'bad');
    const b = f.querySelector<HTMLButtonElement>('.primary')!;
    busy(b, true);
    try {
      await rpc('request_shift_change', { p_date: r.work_date, p_kind: fd.get('kind'), p_colleague: fd.get('who'), p_reason: fd.get('reason') });
      toast('Sent to your area manager.'); m.close(); done();
    } catch (err) { toast((err as Error).message, 'bad'); busy(b, false); }
  });
}

// ── My Attendance & Corrections ─────────────────────────────────────────
const attendance: Page = {
  key: 'attendance', title: 'Attendance', icon: 'list', section: 'phone',
  render(el, ctx) {
    el.innerHTML = empty('Loading…');
    async function load() {
      try {
        const today = wibDate();
        const [rows, cors] = await Promise.all([
          rpc<Row[]>('attendance_days', { p_from: addDays(today, -30), p_to: today, p_include_test: true }),
          q<Row[]>(sb.from('attendance_corrections').select('*').eq('employee_id', ctx.me.employee_id!).order('created_at', { ascending: false }).limit(30)),
        ]);
        const mine = rows.filter((r) => r.employee_id === ctx.me.employee_id && r.status !== 'Day Off' && r.status !== 'Scheduled').reverse();
        el.innerHTML = `<button class="btn primary block" data-new>${icon('edit')}Request a correction</button>
          ${cors.length ? `<h3 class="psec">My corrections</h3><div class="plist">${cors.map((c) => `<div class="prow"><div><b>${esc(dayLabel(c.work_date))}</b>
            <small>${c.req_in?.slice(0, 5) ?? '—'} → ${c.req_out?.slice(0, 5) ?? '—'} · ${esc(c.reason)}</small>${c.decision_note ? `<small class="note-t">Note: ${esc(c.decision_note)}</small>` : ''}</div>
            <div class="r">${pill(c.status, c.status === 'waiting' ? 'Waiting for People team' : c.status)}${c.status === 'waiting' ? `<button class="link small" data-wd="${c.id}">Withdraw</button>` : ''}</div></div>`).join('')}</div>` : ''}
          <h3 class="psec">Last 30 days</h3>
          <div class="plist">${mine.length ? mine.map((r) => `<div class="prow"><div><b>${esc(dayLabel(r.work_date))}</b><small>${esc(r.shift_label ?? 'No shift')}${r.in_at ? ` · in ${wibTime(r.in_at)}` : ''}${r.out_at ? ` · out ${wibTime(r.out_at)}` : ''}</small>
            ${r.is_late && r.paid_from ? `<small>Paid from ${wibTime(r.paid_from)}</small>` : ''}</div>
            <div class="r">${pill(r.status)}<small>${r.paid_minutes != null ? hours(r.paid_minutes) : ''}</small></div></div>`).join('') : empty('No attendance yet.')}</div>`;
        el.querySelector('[data-new]')!.addEventListener('click', () => correctionForm(ctx, rows.filter((r) => r.employee_id === ctx.me.employee_id && r.sched_start && r.status !== 'Day Off'), load));
        el.querySelectorAll<HTMLButtonElement>('[data-wd]').forEach((b) => b.addEventListener('click', async () => {
          try { await rpc('withdraw_correction', { p_id: b.dataset.wd }); toast('Withdrawn.'); load(); } catch (e) { toast((e as Error).message, 'bad'); }
        }));
      } catch (e) { fail(el, e); }
    }
    load();
  },
};

function correctionForm(ctx: Ctx, days: Row[], done: () => void) {
  const opts = days.filter((d) => d.work_date <= wibDate()).reverse();
  if (!opts.length) return toast('You have no shifts in the last 30 days to correct.', 'bad');
  const m = modal('Request a correction', `<form class="form">
    <label>Day<select name="day">${opts.map((d) => `<option value="${d.work_date}">${esc(dayLabel(d.work_date))} · ${esc(d.shift_label)} · ${esc(d.status)}</option>`).join('')}</select></label>
    <div class="row2"><label>Correct clock-in<input type="time" name="in"></label><label>Correct clock-out<input type="time" name="out"></label></div>
    <label>Reason<textarea name="reason" rows="3" required placeholder="e.g. Phone battery died, forgot to clock out"></textarea></label>
    <label>Photo evidence (at least one)<input type="file" name="photos" accept="image/*" multiple required></label>
    <p class="muted small">Times are WIB. Your original punches are kept; the People team sees both.</p>
    <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Send</button></div></form>`);
  const form = m.el.querySelector('form')!;
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(form);
    if (!fd.get('in') && !fd.get('out')) return toast('Give the correct clock-in or clock-out time.', 'bad');
    const files = (fd.getAll('photos') as File[]).filter((f) => f.size);
    if (!files.length) return toast('Add at least one photo.', 'bad');
    const b = form.querySelector<HTMLButtonElement>('.primary');
    busy(b, true, 'Sending…');
    try {
      const paths = [];
      for (const f of files.slice(0, 4)) paths.push(await uploadImage('evidence', ctx.me.user_id, await shrink(f)));
      await rpc('request_correction', { p_date: fd.get('day'), p_in: fd.get('in') || null, p_out: fd.get('out') || null, p_reason: fd.get('reason'), p_photos: paths });
      toast('Sent. The People team will review it.');
      m.close();
      done();
    } catch (err) { toast((err as Error).message, 'bad'); busy(b, false); }
  });
}

// ── Profile ─────────────────────────────────────────────────────────────
const profile: Page = {
  key: 'profile', title: 'Profile', icon: 'user', section: 'phone',
  async render(el, ctx) {
    el.innerHTML = empty('Loading…');
    try {
      const [[e], reqs] = await Promise.all([
        q<Row[]>(sb.from('employees').select('*').eq('id', ctx.me.employee_id!)),
        q<Row[]>(sb.from('photo_requests').select('status, created_at, decision_note').eq('employee_id', ctx.me.employee_id!).neq('status', 'cancelled').order('created_at', { ascending: false }).limit(1)),
      ]);
      const req = reqs[0];
      const url = e.profile_photo_path ? (await signedUrls('profiles', [e.profile_photo_path]))[e.profile_photo_path] : '';
      const store = ctx.stores.find((s) => s.id === e.home_store_id)?.name;
      el.innerHTML = `<div class="pcard profile"><div class="avatar">${url ? `<img src="${url}" alt="Your profile photo">` : icon('user')}</div>
        <h2>${esc(e.full_name)}</h2><p class="muted">${esc(e.position)}${e.ho_role ? ` · ${esc(e.ho_role)}` : ''}${store ? ` · ${esc(store)}` : ''}</p><p class="small">${esc(e.email)}</p>
        ${url ? (req?.status === 'pending' ? `<div class="note">New photo sent ${esc(wibDateTime(req.created_at))}. Waiting for the People team.</div>`
          : `${req?.status === 'rejected' ? `<div class="note bad">Your last new photo was rejected: ${esc(req.decision_note ?? '')}</div>` : ''}<button class="btn block" data-change>${icon('camera')}Change photo</button><p class="muted small">Every clock-in selfie is checked against this photo, so a new one needs approval from the People team.</p>`)
          : `<button class="btn primary block" data-photo>${icon('camera')}Take profile photo</button>`}</div>
        <div data-cam></div>
        <form class="pcard form" data-pw><h3>Change password</h3><label>New password<input type="password" name="pw" minlength="8" required autocomplete="new-password"></label><button class="btn block">Update password</button></form>
        <button class="btn block" data-out>${icon('logout')}Sign out</button>`;
      el.querySelector('[data-photo]')?.addEventListener('click', async () => {
        const blob = await selfie(el.querySelector<HTMLElement>('[data-cam]')!, 'Good light, face the camera, no hat or mask.');
        if (!blob) return;
        const bad = await checkProfilePhoto(blob);
        if (bad) { toast(bad, 'bad'); el.querySelector<HTMLElement>('[data-cam]')!.innerHTML = ''; return; }
        try {
          const path = await uploadImage('profiles', ctx.me.user_id, blob);
          await rpc('set_first_profile_photo', { p_path: path });
          toast('Profile photo saved.');
          go('#/m/profile');
          profile.render(el, ctx, new URLSearchParams());
        } catch (err) { toast((err as Error).message, 'bad'); }
      });
      el.querySelector('[data-change]')?.addEventListener('click', async () => {
        const blob = await selfie(el.querySelector<HTMLElement>('[data-cam]')!, 'Good light, face the camera, no hat or mask.');
        if (!blob) return;
        const bad = await checkProfilePhoto(blob);
        if (bad) { toast(bad, 'bad'); el.querySelector<HTMLElement>('[data-cam]')!.innerHTML = ''; return; }
        try {
          const path = await uploadImage('profiles', ctx.me.user_id, blob);
          await rpc('request_profile_photo', { p_path: path });
          toast('Sent to the People team for approval.');
          profile.render(el, ctx, new URLSearchParams());
        } catch (err) { toast((err as Error).message, 'bad'); }
      });
      el.querySelector('[data-pw]')!.addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const pw = String(new FormData(ev.target as HTMLFormElement).get('pw'));
        const { error } = await sb.auth.updateUser({ password: pw });
        if (error) toast(error.message, 'bad'); else { toast('Password updated.'); (ev.target as HTMLFormElement).reset(); }
      });
      el.querySelector('[data-out]')!.addEventListener('click', async () => { localStorage.removeItem('pragma.ctx'); await sb.auth.signOut(); location.hash = ''; location.reload(); });
    } catch (err) { fail(el, err); }
  },
};

export const PHONE_PAGES: Page[] = [home, clock, shift, ...REQUEST_PAGES, attendance, ...PEOPLE_PHONE_PAGES, profile];
