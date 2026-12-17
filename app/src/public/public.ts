// Public pages that need no login (Phase 4b):
//   #/apply            job application wizard (6 steps)
//   #/join?t=…         onboarding form for a new hire or an existing barista
//   #/assess?t=…       HO probation review (boss link or employee link)
//   #/sign?t=…         read and sign a contract on the phone
// They run on the public key and can only call the functions granted to visitors.
import { sb, rpc, wibDateTime, type Row } from '../supa';
import { esc, icon, toast, busy } from '../ui';
import { shrink } from '../m/camera';
import { MANAGER_Q, MANAGER_TEXT, EMPLOYEE_Q, EMPLOYEE_TEXT, SCALE } from './questions';


function shell(app: HTMLElement, title: string, sub = '') {
  app.innerHTML = `<div class="pub"><header class="pub-h"><img src="./icon.svg" alt="" width="30" height="30"/><div><b>Arusta</b><small>${esc(sub || 'Development')}</small></div></header>
    <main class="pub-main"><h1>${esc(title)}</h1><div id="pub"></div></main>
    <footer class="pub-f">Test system · sample data only. Your data is kept private and only seen by the People team.</footer></div>`;
  return app.querySelector<HTMLElement>('#pub')!;
}
const msg = (el: HTMLElement, title: string, text: string, tone = '') =>
  (el.innerHTML = `<div class="pub-card center ${tone}"><div class="tick">${icon(tone === 'bad' ? 'info' : 'check')}</div><h2>${esc(title)}</h2><p class="muted">${esc(text)}</p></div>`);
const longDate = (d: string) => new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' }).format(new Date(d + 'T00:00:00Z'));
const uuidOk = (t: string | null) => !!t && /^[0-9a-f-]{36}$/i.test(t);

/** Upload a file into a link's folder. Images are shrunk first. */
async function upload(folder: string, name: string, file: Blob): Promise<string> {
  const isPdf = file.type === 'application/pdf';
  if (!isPdf && !file.type.startsWith('image/')) throw new Error('Use a photo (JPG/PNG) or a PDF.');
  const blob = isPdf ? file : await shrink(file, 1800, 0.85);
  if (blob.size > 5 * 1024 * 1024) throw new Error('The file is larger than 5 MB.');
  const path = `${folder}/${name}-${Date.now()}.${isPdf ? 'pdf' : 'jpg'}`;
  const { error } = await sb.storage.from('documents').upload(path, blob, { contentType: isPdf ? 'application/pdf' : 'image/jpeg' });
  if (error) throw new Error(error.message.includes('row-level') ? 'This link has expired. Please start again.' : error.message);
  return path;
}

/** Address → map point with OpenStreetMap (free, no key). */
async function geocode(address: string): Promise<{ lat: number; lng: number } | null> {
  try {
    const r = await fetch(`https://nominatim.openstreetmap.org/search?format=json&limit=1&countrycodes=id&q=${encodeURIComponent(address)}`, { headers: { Accept: 'application/json' } });
    const j = await r.json();
    return j[0] ? { lat: Number(j[0].lat), lng: Number(j[0].lon) } : null;
  } catch { return null; }
}
function myLocation(): Promise<{ lat: number; lng: number } | null> {
  return new Promise((res) => {
    if (!navigator.geolocation) return res(null);
    navigator.geolocation.getCurrentPosition((p) => res({ lat: p.coords.latitude, lng: p.coords.longitude }), () => res(null), { enableHighAccuracy: true, timeout: 12000 });
  });
}

export async function renderPublic(app: HTMLElement, path: string, params: URLSearchParams) {
  document.title = 'Arusta';
  if (path === '/apply') return apply(app);
  if (path === '/join') return join(app, params.get('t'));
  if (path === '/assess') return assess(app, params.get('t'));
  if (path === '/sign') return sign(app, params.get('t'));
}

// ═════════════════════════════════════════════════════════════════════════
// Apply (7.2): 6 steps, one section per page
// ═════════════════════════════════════════════════════════════════════════
const STEPS = ['Job', 'About you', 'Where you live', 'Experience', 'Documents', 'Send'];

async function apply(app: HTMLElement) {
  const el = shell(app, 'Join our team', 'Careers');
  el.innerHTML = '<div class="pub-card"><p class="muted">Loading…</p></div>';
  let jobs: Row[];
  try { jobs = await rpc<Row[]>('open_jobs'); } catch (e) { return msg(el, 'Something went wrong', (e as Error).message, 'bad'); }
  if (!jobs.length) return msg(el, 'No open jobs right now', 'Please check again soon.');
  const s: Row = { step: 0, job: jobs[0].id, token: null };
  const stepper = () => `<ol class="steps">${STEPS.map((t, i) => `<li class="${i < s.step ? 'st-done' : i === s.step ? 'st-now' : ''}"><span>${i + 1}</span><small>${t}</small></li>`).join('')}</ol>`;
  const nav = (next = 'Next') => `<div class="pub-nav">${s.step ? '<button type="button" class="btn" data-back>Back</button>' : '<span></span>'}<button class="btn primary">${esc(next)}</button></div>`;
  const val = (k: string) => esc(s[k] ?? '');

  function draw() {
    let body = '';
    if (s.step === 0) {
      const j = jobs.find((x) => x.id === s.job)!;
      body = `<div class="tabs pub-tabs">${jobs.map((x) => `<button type="button" class="tab ${x.id === s.job ? 'on' : ''}" data-job="${x.id}">${esc(x.title)}</button>`).join('')}</div>
        <div class="job"><p class="muted small">${esc(j.location_note ?? '')}</p><h3>What you do</h3><p>${esc(j.description)}</p><h3>What we look for</h3><p>${esc(j.requirements)}</p></div>${nav('Apply for this job')}`;
    } else if (s.step === 1) {
      body = `<label>Full name (as on KTP)<input name="full_name" value="${val('full_name')}" required autocomplete="name"></label>
        <label>Email<input type="email" name="email" value="${val('email')}" required autocomplete="email"></label>
        <label>Phone (WhatsApp)<input type="tel" name="phone" value="${val('phone')}" required autocomplete="tel" placeholder="08…"></label>
        <label>Birth date<input type="date" name="birth_date" value="${val('birth_date')}" required></label>${nav()}`;
    } else if (s.step === 2) {
      body = `<label>Home address<textarea name="address" rows="3" required placeholder="Street, area, city">${val('address')}</textarea></label>
        <div class="row-btns"><button type="button" class="btn" data-geo>${icon('pin')}Find this address</button><button type="button" class="btn" data-here>${icon('pin')}Use where I am now</button></div>
        <div class="note" data-near>${s.near ? esc(s.near) : 'We check how far you live from our nearest store. Within 10 km is best.'}</div>${nav()}`;
    } else if (s.step === 3) {
      body = `<label>Education<select name="education">${['', 'SMA / SMK', 'D3', 'S1', 'Other'].map((o) => `<option ${s.education === o ? 'selected' : ''}>${o}</option>`).join('')}</select></label>
        <label>Last job (if any)<input name="last_job" value="${val('last_job')}" placeholder="e.g. Barista at a café, 1 year"></label>
        <label>Tell us about your experience<textarea name="experience" rows="3">${val('experience')}</textarea></label>
        <label>When can you work?<select name="availability">${['Full-time', 'Part-time', 'Weekends only'].map((o) => `<option ${s.availability === o ? 'selected' : ''}>${o}</option>`).join('')}</select></label>
        <label>Expected monthly pay (Rp)<input name="expected_salary" inputmode="numeric" value="${val('expected_salary')}"></label>${nav()}`;
    } else if (s.step === 4) {
      body = `<div class="up-row"><div><b>CV</b> <span class="muted small">required · PDF or photo</span><div class="small ${s.cv_path ? 'ok-t' : 'muted'}" data-st="cv">${s.cv_path ? '✓ Uploaded' : 'Not uploaded yet'}</div></div>
          <label class="btn">${icon('plus')}Choose<input type="file" data-up="cv" accept="application/pdf,image/*" hidden></label></div>
        <div class="up-row"><div><b>Last payslip</b> <span class="muted small">optional</span><div class="small ${s.payslip_path ? 'ok-t' : 'muted'}" data-st="payslip">${s.payslip_path ? '✓ Uploaded' : 'Not uploaded'}</div></div>
          <label class="btn">${icon('plus')}Choose<input type="file" data-up="payslip" accept="application/pdf,image/*" hidden></label></div>${nav()}`;
    } else {
      const j = jobs.find((x) => x.id === s.job)!;
      body = `<dl class="review">${[['Job', j.title], ['Name', s.full_name], ['Email', s.email], ['Phone', s.phone], ['Birth date', s.birth_date], ['Address', s.address],
        ['Nearest store', s.near ?? 'Not checked'], ['Education', s.education], ['Last job', s.last_job], ['Available', s.availability], ['Expected pay', s.expected_salary ? 'Rp ' + s.expected_salary : ''],
        ['CV', s.cv_path ? '✓' : '—'], ['Payslip', s.payslip_path ? '✓' : '—']].map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v ?? '')}</dd>`).join('')}</dl>
        <label class="chk"><input type="checkbox" name="ok" required> The information is true, and Arusta may keep it to process my application.</label>${nav('Send application')}`;
    }
    el.innerHTML = `${stepper()}<form class="pub-card form">${body}</form>`;
    wire();
  }
  function wire() {
    const form = el.querySelector('form')!;
    el.querySelectorAll<HTMLButtonElement>('[data-job]').forEach((b) => b.addEventListener('click', () => { s.job = b.dataset.job; s.token = null; draw(); }));
    el.querySelector('[data-back]')?.addEventListener('click', () => { keep(form); s.step--; draw(); });
    const nearEl = el.querySelector<HTMLElement>('[data-near]');
    const setPoint = async (p: { lat: number; lng: number } | null, how: string) => {
      if (!p) { nearEl!.textContent = how === 'gps' ? 'Could not get your location. Allow location, or type the address.' : 'Address not found on the map. Add the area and city, or use where you are now.'; return; }
      s.lat = p.lat; s.lng = p.lng;
      const [n] = await rpc<Row[]>('nearest_store', { p_lat: p.lat, p_lng: p.lng });
      s.near = n ? `${n.store_name}, about ${n.km} km away${Number(n.km) <= 10 ? ' ✓' : ''}` : 'Location saved.';
      nearEl!.textContent = s.near;
    };
    el.querySelector<HTMLButtonElement>('[data-geo]')?.addEventListener('click', async (e) => {
      const addr = (form.elements.namedItem('address') as HTMLTextAreaElement).value.trim();
      if (!addr) return toast('Type your address first.', 'bad');
      busy(e.currentTarget as HTMLButtonElement, true); await setPoint(await geocode(addr), 'geo'); busy(e.currentTarget as HTMLButtonElement, false);
    });
    el.querySelector<HTMLButtonElement>('[data-here]')?.addEventListener('click', async (e) => {
      busy(e.currentTarget as HTMLButtonElement, true); await setPoint(await myLocation(), 'gps'); busy(e.currentTarget as HTMLButtonElement, false);
    });
    el.querySelectorAll<HTMLInputElement>('[data-up]').forEach((inp) => inp.addEventListener('change', async () => {
      const f = inp.files?.[0]; if (!f) return;
      const k = inp.dataset.up!, st = el.querySelector<HTMLElement>(`[data-st="${k}"]`)!;
      st.textContent = 'Uploading…';
      try { s[k + '_path'] = await upload('app-' + s.token, k, f); st.textContent = '✓ Uploaded'; st.className = 'small ok-t'; }
      catch (err) { st.textContent = (err as Error).message; st.className = 'small bad-t'; }
    }));
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      keep(form);
      const btn = form.querySelector<HTMLButtonElement>('.pub-nav .primary');
      try {
        if (s.step === 0 && !s.token) { busy(btn, true); s.token = await rpc<string>('start_application', { p_opening: s.job }); }
        if (s.step === 2 && !s.lat && s.address) { busy(btn, true); await setPoint(await geocode(s.address), 'geo'); }
        if (s.step === 4 && !s.cv_path) return toast('Upload your CV first.', 'bad');
        if (s.step === 5) {
          busy(btn, true, 'Sending…');
          const ref = await rpc<string>('submit_application', { p_token: s.token, p: {
            full_name: s.full_name, email: s.email, phone: s.phone, birth_date: s.birth_date, address: s.address, lat: s.lat ?? '', lng: s.lng ?? '',
            education: s.education, last_job: s.last_job, experience: s.experience, availability: s.availability, expected_salary: s.expected_salary,
            cv_path: s.cv_path, payslip_path: s.payslip_path ?? '' } });
          return msg(el, 'Application sent!', `Thank you, ${s.full_name}. Your reference is ${ref}. The People team will contact you by WhatsApp or email.`);
        }
        s.step++;
        draw();
        window.scrollTo(0, 0);
      } catch (err) { toast((err as Error).message, 'bad'); busy(btn, false); }
    });
  }
  function keep(form: HTMLFormElement) {
    new FormData(form).forEach((v, k) => { if (k !== 'ok') s[k] = String(v).trim(); });
  }
  draw();
}

// ═════════════════════════════════════════════════════════════════════════
// Onboarding (7.3)
// ═════════════════════════════════════════════════════════════════════════
const ONB_DOCS: [string, string, boolean][] = [['KTP', 'KTP (ID card)', true], ['KK', 'Kartu Keluarga', false], ['NPWP card', 'NPWP card', false],
  ['BPJS card', 'BPJS card', false], ['Bank book', 'Bank book (first page)', false], ['Diploma', 'Last diploma', false], ['Photo', 'Formal photo', false]];

async function join(app: HTMLElement, token: string | null) {
  const el = shell(app, 'Onboarding form', 'People team');
  if (!uuidOk(token)) return msg(el, 'Link not valid', 'Ask the People team for your onboarding link.', 'bad');
  let f: Row | undefined;
  try { [f] = await rpc<Row[]>('onboarding_get', { p_token: token }); } catch (e) { return msg(el, 'Something went wrong', (e as Error).message, 'bad'); }
  if (!f) return msg(el, 'Link not valid', 'This link was replaced or cancelled. Ask the People team for a new one.', 'bad');
  if (f.status === 'submitted') return msg(el, 'Thank you!', 'Your form is with the People team. You will hear from them soon.');
  if (f.status === 'approved') return msg(el, 'All done', 'Your form was approved. Welcome to the team!');
  const p: Row = f.prefill ?? {};
  const docs: Record<string, string> = {};
  let point: { lat: number; lng: number } | null = null;
  const inp = (k: string, label: string, opts = '') => `<label>${esc(label)}<input name="${k}" value="${esc(k === 'full_name' ? f!.full_name : p[k] ?? '')}" ${opts}></label>`;
  el.innerHTML = `${f.note ? `<div class="note warn">The People team asked you to fix something: ${esc(f.note)}</div>` : ''}
    <div class="pub-card"><p>Halo <b>${esc(f.full_name)}</b>! ${f.kind === 'new' ? `You are joining as <b>${esc(f.emp_position === 'HO' ? f.ho_role : `Barista (${f.emp_position})`)}</b>${f.store_name ? ` at <b>${esc(f.store_name)}</b>` : ''}${f.start_date ? ` from <b>${esc(longDate(f.start_date))}</b>` : ''}.` : 'Please check and complete your employee data.'} It takes about 10 minutes.</p></div>
    <form class="pub-card form">
      <h3>About you</h3>
      ${inp('full_name', 'Full name (as on KTP)', 'required')}${inp('phone', 'Phone (WhatsApp)', 'type="tel" required')}
      <label>Birth date<input type="date" name="birth_date" value="${esc(p.birth_date ?? '')}" required></label>
      ${inp('nik', 'NIK (16 digits on your KTP)', 'inputmode="numeric" pattern="\\d{16}" required')}
      <label>Home address<textarea name="address" rows="3" required>${esc(p.address ?? '')}</textarea></label>
      ${f.store_name ? `<div class="row-btns"><button type="button" class="btn" data-geo>${icon('pin')}Check distance to ${esc(f.store_name)}</button><button type="button" class="btn" data-here>${icon('pin')}Use where I am now</button></div><div class="note" data-near>Optional: how far you live from the store.</div>` : ''}
      <h3>Emergency contact</h3>${inp('emergency_name', 'Name and relation', 'required placeholder="e.g. Ibu Siti (mother)"')}${inp('emergency_phone', 'Phone', 'type="tel" required')}
      <h3>Bank and tax</h3>${inp('bank_name', 'Bank', 'required placeholder="e.g. BCA"')}${inp('bank_account', 'Account number', 'inputmode="numeric" required')}
      ${inp('npwp', 'NPWP (if you have one)')}${inp('bpjs_kes', 'BPJS Kesehatan number (if any)')}${inp('bpjs_tk', 'BPJS Ketenagakerjaan number (if any)')}
      <h3>Documents</h3><p class="muted small">Photos or PDFs, up to 5 MB each.</p>
      ${ONB_DOCS.map(([k, label, req]) => `<div class="up-row"><div><b>${esc(label)}</b>${req ? ' <span class="muted small">required</span>' : ''}<div class="small muted" data-st="${esc(k)}">Not uploaded</div></div>
        <label class="btn">${icon('plus')}Choose<input type="file" data-doc="${esc(k)}" accept="application/pdf,image/*" hidden></label></div>`).join('')}
      <label class="chk"><input type="checkbox" required> The information is true and Arusta may keep it for my employment.</label>
      <button class="btn primary block">Send to the People team</button></form>`;
  const form = el.querySelector('form')!;
  const near = el.querySelector<HTMLElement>('[data-near]');
  const show = (q: { lat: number; lng: number } | null) => {
    if (!q) return (near!.textContent = 'Could not find it. You can skip this.');
    point = q;
    if (f!.store_lat == null) return (near!.textContent = 'Location saved.');
    const R = 6371, rad = Math.PI / 180, dLat = (f!.store_lat - q.lat) * rad, dLng = (f!.store_lng - q.lng) * rad;
    const a = Math.sin(dLat / 2) ** 2 + Math.cos(q.lat * rad) * Math.cos(f!.store_lat * rad) * Math.sin(dLng / 2) ** 2;
    near!.textContent = `About ${(2 * R * Math.asin(Math.sqrt(a))).toFixed(1)} km from ${f!.store_name} (straight line).`;
  };
  el.querySelector<HTMLButtonElement>('[data-geo]')?.addEventListener('click', async () => show(await geocode((form.elements.namedItem('address') as HTMLTextAreaElement).value)));
  el.querySelector<HTMLButtonElement>('[data-here]')?.addEventListener('click', async () => show(await myLocation()));
  el.querySelectorAll<HTMLInputElement>('[data-doc]').forEach((i) => i.addEventListener('change', async () => {
    const file = i.files?.[0]; if (!file) return;
    const k = i.dataset.doc!, st = el.querySelector<HTMLElement>(`[data-st="${k}"]`)!;
    st.textContent = 'Uploading…'; st.className = 'small muted';
    try { docs[k] = await upload('onb-' + token, k.toLowerCase().replace(/\W+/g, '-'), file); st.textContent = '✓ Uploaded'; st.className = 'small ok-t'; }
    catch (err) { st.textContent = (err as Error).message; st.className = 'small bad-t'; }
  }));
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!docs.KTP) return toast('Upload a photo of your KTP.', 'bad');
    const data: Row = {};
    new FormData(form).forEach((v, k) => { data[k] = String(v).trim(); });
    const btn = form.querySelector<HTMLButtonElement>('button.primary');
    busy(btn, true, 'Sending…');
    try {
      await rpc('onboarding_submit', { p_token: token, p_data: data, p_docs: docs, p_lat: point?.lat ?? null, p_lng: point?.lng ?? null });
      msg(el, 'Thank you!', 'Your form is with the People team. You will hear from them soon.');
      window.scrollTo(0, 0);
    } catch (err) { toast((err as Error).message, 'bad'); busy(btn, false); }
  });
}

// ═════════════════════════════════════════════════════════════════════════
// HO probation review (7.8)
// ═════════════════════════════════════════════════════════════════════════
const rating = (name: string, q: string) => `<fieldset class="rate"><legend>${esc(q)}</legend>${SCALE.map((s, i) =>
  `<label><input type="radio" name="${name}" value="${i + 1}" required><span>${i + 1}</span><small>${s}</small></label>`).join('')}</fieldset>`;

async function assess(app: HTMLElement, token: string | null) {
  const el = shell(app, 'Probation review', 'People team');
  if (!uuidOk(token)) return msg(el, 'Link not valid', 'Ask the People team for your link.', 'bad');
  let r: Row | undefined;
  try { [r] = await rpc<Row[]>('assess_get', { p_token: token }); } catch (e) { return msg(el, 'Something went wrong', (e as Error).message, 'bad'); }
  if (!r) return msg(el, 'Link not valid', 'Ask the People team for your link.', 'bad');
  const end = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' }).format(new Date(r.probation_end + 'T00:00:00Z'));
  const opens = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'long', timeZone: 'UTC' }).format(new Date(r.final_opens + 'T00:00:00Z'));
  const again = () => assess(app, token);

  if (r.who === 'employee') {
    if (r.employee_done) return msg(el, 'Thank you!', 'Your feedback reached the People team.');
    if (!r.is_final_open) return msg(el, `Hi ${r.employee_name}`, `Your new-joiner feedback opens on ${opens}. Your probation ends ${end}.`);
    el.innerHTML = `<div class="pub-card"><p>Hi <b>${esc(r.employee_name)}</b>! Your probation ends <b>${esc(end)}</b>. Tell us honestly how your first months went. Only the People team reads this.</p></div>
      <form class="pub-card form">${EMPLOYEE_Q.map((q, i) => rating('q' + i, q)).join('')}
        <label>${esc(EMPLOYEE_TEXT[0])}<textarea name="good" rows="3" required></textarea></label>
        <label>${esc(EMPLOYEE_TEXT[1])}<textarea name="better" rows="3" required></textarea></label>
        <button class="btn primary block">Send feedback</button></form>`;
    const form = el.querySelector('form')!;
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const fd = new FormData(form);
      busy(form.querySelector('button'), true);
      try {
        await rpc('assess_submit_employee', { p_token: token, p_ratings: EMPLOYEE_Q.map((_, i) => Number(fd.get('q' + i))), p_good: fd.get('good'), p_better: fd.get('better') });
        again();
      } catch (err) { toast((err as Error).message, 'bad'); busy(form.querySelector('button'), false); }
    });
    return;
  }

  // Boss link.
  if (r.manager_done) return msg(el, 'Review sent', `Thank you. The People team will make the final decision for ${r.employee_name}.`);
  const objectives: Row[] = r.objectives ?? [];
  const head = `<div class="pub-card"><p><b>${esc(r.employee_name)}</b>${r.ho_role ? ` · ${esc(r.ho_role)}` : ''}<br><span class="muted">Probation ends ${esc(end)} · reviewer ${esc(r.boss_name ?? '')}</span></p></div>`;
  if (!r.is_final_open || !r.objectives_set) {
    const rows = objectives.length ? objectives : [{ objective: '', how: '' }];
    el.innerHTML = `${head}<form class="pub-card form" data-obj><h3>Objectives (up to 7)</h3>
      <p class="muted small">What should ${esc(r.employee_name)} achieve during probation, and how? You can edit these until the final review opens on ${esc(opens)}.</p>
      <div data-rows>${rows.map((o) => objRow(o)).join('')}</div>
      <button type="button" class="btn" data-add>${icon('plus')}Add objective</button>
      <button class="btn primary block">Save objectives</button>
      ${r.is_final_open ? '' : `<p class="muted small">The final review (outcomes, manager 360 and Pass/Fail) opens on ${esc(opens)}. We will send you the same link again.</p>`}</form>`;
    const box = el.querySelector<HTMLElement>('[data-rows]')!;
    const renumber = () => box.querySelectorAll('.obj-n').forEach((n, i) => (n.textContent = String(i + 1)));
    box.addEventListener('click', (e) => { const b = (e.target as HTMLElement).closest('[data-del]'); if (b && box.children.length > 1) { b.closest('.obj')!.remove(); renumber(); } });
    el.querySelector('[data-add]')!.addEventListener('click', () => {
      if (box.children.length >= 7) return toast('Up to 7 objectives.', 'bad');
      box.insertAdjacentHTML('beforeend', objRow({ objective: '', how: '' })); renumber();
    });
    renumber();
    const form = el.querySelector<HTMLFormElement>('[data-obj]')!;
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const list = [...box.querySelectorAll('.obj')].map((o) => ({ objective: (o.querySelector('[name=objective]') as HTMLTextAreaElement).value, how: (o.querySelector('[name=how]') as HTMLTextAreaElement).value }));
      busy(form.querySelector('button.primary'), true);
      try { await rpc('assess_save_objectives', { p_token: token, p_objectives: list }); toast('Objectives saved.'); again(); }
      catch (err) { toast((err as Error).message, 'bad'); busy(form.querySelector('button.primary'), false); }
    });
    return;
  }
  el.innerHTML = `${head}<form class="pub-card form"><h3>1 · Outcome of each objective</h3>
    ${objectives.map((o, i) => `<div class="obj done"><b>${i + 1}. ${esc(o.objective)}</b>${o.how ? `<div class="muted small">How: ${esc(o.how)}</div>` : ''}
      <label>What actually happened<textarea name="out${i}" rows="2" required></textarea></label>${rating('sc' + i, 'Score')}</div>`).join('')}
    <h3>2 · Manager 360</h3>${MANAGER_Q.map((q, i) => rating('m' + i, q)).join('')}
    <label>${esc(MANAGER_TEXT[0])}<textarea name="strengths" rows="3" required></textarea></label>
    <label>${esc(MANAGER_TEXT[1])}<textarea name="improve" rows="3" required></textarea></label>
    <h3>3 · Your recommendation</h3>
    <div class="passfail"><label><input type="radio" name="rec" value="pass" required><span>Pass</span></label><label><input type="radio" name="rec" value="fail"><span>Fail</span></label></div>
    <p class="muted small">The People team makes the final decision (pass, extend or end).</p>
    <button class="btn primary block">Send review</button></form>`;
  const form = el.querySelector('form')!;
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(form);
    busy(form.querySelector('button.primary'), true);
    try {
      await rpc('assess_submit_final', { p_token: token,
        p_outcomes: objectives.map((_, i) => ({ outcome: fd.get('out' + i), score: Number(fd.get('sc' + i)) })),
        p_ratings: MANAGER_Q.map((_, i) => Number(fd.get('m' + i))), p_strengths: fd.get('strengths'), p_improve: fd.get('improve'), p_recommendation: fd.get('rec') });
      again();
    } catch (err) { toast((err as Error).message, 'bad'); busy(form.querySelector('button.primary'), false); }
  });
}
const objRow = (o: Row) => `<div class="obj"><div class="obj-h"><b>Objective <span class="obj-n"></span></b><button type="button" class="icon-btn" data-del aria-label="Remove">${icon('x')}</button></div>
  <textarea name="objective" rows="2" required placeholder="e.g. Close the monthly books by day 5">${esc(o.objective)}</textarea>
  <textarea name="how" rows="2" placeholder="How (optional), e.g. using the closing checklist">${esc(o.how ?? '')}</textarea></div>`;

// ═════════════════════════════════════════════════════════════════════════
// Sign a contract (7.9)
// ═════════════════════════════════════════════════════════════════════════
/** The contract text comes from a People-team template; keep only plain formatting. */
function clean(html: string): string {
  const doc = new DOMParser().parseFromString(`<div>${html}</div>`, 'text/html');
  doc.querySelectorAll('script, style, iframe, object, embed, link, meta, form, input, button').forEach((n) => n.remove());
  doc.querySelectorAll('*').forEach((n) => [...n.attributes].forEach((a) => {
    if (/^on/i.test(a.name) || (/^(href|src)$/i.test(a.name) && /^\s*javascript:/i.test(a.value))) n.removeAttribute(a.name);
  }));
  return doc.body.firstElementChild!.innerHTML;
}

async function sign(app: HTMLElement, token: string | null) {
  const el = shell(app, 'Your contract', 'People team');
  if (!uuidOk(token)) return msg(el, 'Link not valid', 'Ask the People team for your signing link.', 'bad');
  let d: Row | undefined;
  try { [d] = await rpc<Row[]>('sign_get', { p_token: token }); } catch (e) { return msg(el, 'Something went wrong', (e as Error).message, 'bad'); }
  if (!d) return msg(el, 'Link not valid', 'Ask the People team for your signing link.', 'bad');
  if (!['sent', 'signed'].includes(d.status)) return msg(el, 'Link not valid', 'This contract was withdrawn. Ask the People team.', 'bad');
  const body = clean(d.body_html ?? '');
  if (d.status === 'signed') {
    el.innerHTML = `<div class="note ok">Signed ${esc(wibDateTime(d.signed_at))} WIB. The People team has your signed copy.</div><article class="pub-card contract">${body}</article>`;
    return;
  }
  el.innerHTML = `<p class="muted small">No. ${esc(d.number)} · Read it to the end, then sign below.</p>
    <article class="pub-card contract">${body}</article>
    <form class="pub-card form" data-sign><h3>Sign</h3>
      <label>Your full name<input name="name" value="${esc(d.full_name ?? '')}" required autocomplete="name"></label>
      <div class="sig-wrap"><canvas class="sig" width="600" height="220" aria-label="Signature pad"></canvas><button type="button" class="btn sm" data-clear>Clear</button></div>
      <p class="muted small">Sign with your finger in the box.</p>
      <label class="chk"><input type="checkbox" name="ok" required> I have read this contract and I agree to it.</label>
      <button class="btn primary block">Sign contract</button>
      <details><summary>Or upload a signed copy instead</summary><p class="small muted">Print, sign and photograph every page (or scan to one PDF).</p>
        <label class="btn">${icon('plus')}Choose file<input type="file" data-upload accept="application/pdf,image/*" hidden></label></details></form>`;
  const canvas = el.querySelector<HTMLCanvasElement>('canvas')!;
  const ctx = canvas.getContext('2d')!;
  ctx.lineWidth = 3; ctx.lineCap = 'round'; ctx.lineJoin = 'round'; ctx.strokeStyle = '#0f201c';
  let drawing = false, inked = false;
  const pos = (e: PointerEvent) => { const b = canvas.getBoundingClientRect(); return [(e.clientX - b.left) * (canvas.width / b.width), (e.clientY - b.top) * (canvas.height / b.height)]; };
  canvas.addEventListener('pointerdown', (e) => { drawing = true; canvas.setPointerCapture(e.pointerId); const [x, y] = pos(e); ctx.beginPath(); ctx.moveTo(x, y); });
  canvas.addEventListener('pointermove', (e) => { if (!drawing) return; const [x, y] = pos(e); ctx.lineTo(x, y); ctx.stroke(); inked = true; });
  canvas.addEventListener('pointerup', () => { drawing = false; });
  el.querySelector('[data-clear]')!.addEventListener('click', () => { ctx.clearRect(0, 0, canvas.width, canvas.height); inked = false; });
  const form = el.querySelector<HTMLFormElement>('[data-sign]')!;
  const folder = 'sign-' + token;
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (!inked) return toast('Draw your signature in the box.', 'bad');
    const name = String(new FormData(form).get('name')).trim();
    const btn = form.querySelector<HTMLButtonElement>('button.primary');
    busy(btn, true, 'Signing…');
    try {
      const png: Blob = await new Promise((res) => canvas.toBlob((b) => res(b!), 'image/png'));
      const sigPath = `${folder}/signature-${Date.now()}.png`;
      const up1 = await sb.storage.from('documents').upload(sigPath, png, { contentType: 'image/png' });
      if (up1.error) throw new Error(up1.error.message);
      const pdf = await contractPdf(el.querySelector('.contract')!, d!.number, name, canvas.toDataURL('image/png'));
      const pdfPath = `${folder}/contract-${Date.now()}.pdf`;
      const up2 = await sb.storage.from('documents').upload(pdfPath, pdf, { contentType: 'application/pdf' });
      if (up2.error) throw new Error(up2.error.message);
      await rpc('sign_submit', { p_token: token, p_name: name, p_signature: sigPath, p_pdf: pdfPath, p_upload: null });
      msg(el, 'Contract signed', `Thank you, ${name}. The People team has your signed copy.`);
      window.scrollTo(0, 0);
    } catch (err) { toast((err as Error).message, 'bad'); busy(btn, false); }
  });
  el.querySelector<HTMLInputElement>('[data-upload]')!.addEventListener('change', async (e) => {
    const file = (e.target as HTMLInputElement).files?.[0]; if (!file) return;
    const name = String(new FormData(form).get('name')).trim();
    if (!name) return toast('Type your full name first.', 'bad');
    try {
      const path = await upload(folder, 'signed-copy', file);
      await rpc('sign_submit', { p_token: token, p_name: name, p_signature: null, p_pdf: null, p_upload: path });
      msg(el, 'Signed copy received', `Thank you, ${name}. The People team will check it.`);
    } catch (err) { toast((err as Error).message, 'bad'); }
  });
}

// jsPDF's built-in font covers Latin-1 only, so swap typographic marks for plain ones.
const PDF_SWAP: Record<string, string> = { '\u201c': '"', '\u201d': '"', '\u2018': "'", '\u2019': "'", '\u2013': '-', '\u2014': '-', '\u00b7': '-', '\u2022': '-' };
const pdfText = (t: string) => t.replace(/[^\x20-\x7E\u00A0-\u00FF]/g, (c) => PDF_SWAP[c] ?? '');

/** The signed result as a PDF: the contract text, then the signature, name and time. */
async function contractPdf(article: HTMLElement, number: string, name: string, sigDataUrl: string): Promise<Blob> {
  const { jsPDF } = await import('jspdf');
  const doc = new jsPDF({ unit: 'mm', format: 'a4' });
  const W = 210, M = 18, maxW = W - 2 * M;
  let y = M;
  const line = (text: string, size = 10.5, bold = false, gap = 2) => {
    doc.setFont('helvetica', bold ? 'bold' : 'normal'); doc.setFontSize(size);
    for (const l of doc.splitTextToSize(pdfText(text), maxW)) {
      if (y > 280) { doc.addPage(); y = M; }
      doc.text(l, M, y); y += size * 0.45;
    }
    y += gap;
  };
  for (const n of article.querySelectorAll<HTMLElement>('h1, h2, h3, p, li, tr')) {
    const t = n.tagName === 'TR' ? [...n.children].map((c) => (c as HTMLElement).innerText.trim()).join(': ') : n.innerText.trim();
    if (!t) continue;
    if (n.tagName === 'H2' || n.tagName === 'H1') line(t, 15, true, 3);
    else if (n.tagName === 'H3') line(t, 11.5, true, 1);
    else line(t);
  }
  if (y > 230) { doc.addPage(); y = M; }
  y += 6;
  line('Signed by the Employee', 11.5, true, 1);
  doc.addImage(sigDataUrl, 'PNG', M, y, 70, 26, undefined, 'FAST'); y += 30;
  const at = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Jakarta', dateStyle: 'long', timeStyle: 'short' }).format(new Date());
  line(`${name}`, 10.5, true, 0);
  line(`Signed electronically on ${at} WIB - contract ${number}`, 9);
  return doc.output('blob');
}
