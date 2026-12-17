// Phone pages for Phase 2: My Leave, My Claims, Approvals.
import { sb, q, rpc, uploadImage, signedUrls, wibDate, wibTime, dayLabel, type Row } from '../supa';
import { esc, icon, toast, fail, empty, modal, busy, pill } from '../ui';
import { openLeave, openClaim, statusPill, dateRange, historyHtml, rp } from '../requests';
import { badgesChanged, type Ctx, type Page } from '../web/pages';
import { shrink } from './camera';

/** Upload picked files to the evidence bucket: photos are shrunk, PDFs go as they are. */
async function uploadFiles(ctx: Ctx, files: File[]): Promise<string[]> {
  const out: string[] = [];
  for (const f of files) {
    if (f.type === 'application/pdf') {
      if (f.size > 5 * 1024 * 1024) throw new Error(`${f.name} is over 5 MB.`);
      out.push(await uploadImage('evidence', ctx.me.user_id, f, 'pdf'));
    } else out.push(await uploadImage('evidence', ctx.me.user_id, await shrink(f)));
  }
  return out;
}

async function thumbs(paths: string[]) {
  if (!paths.length) return '';
  const urls = await signedUrls('evidence', paths);
  return `<div class="thumbs big">${paths.map((p) => urls[p] ? (p.endsWith('.pdf')
    ? `<a class="thumb" href="${esc(urls[p])}" target="_blank" rel="noopener" title="PDF">${icon('file')}</a>`
    : `<a class="thumb" href="${esc(urls[p])}" target="_blank" rel="noopener"><img src="${esc(urls[p])}" alt="Document"></a>`) : '').join('')}</div>`;
}

// ── My Leave ────────────────────────────────────────────────────────────
const leave: Page = {
  key: 'leave', title: 'My Leave', icon: 'sun', section: 'phone', tab: true,
  render(el, ctx) {
    const year = Number(wibDate().slice(0, 4));
    let kind = 'barista';
    let bal: Row[] = [];
    async function load() {
      el.innerHTML = empty('Loading…');
      try {
        const [emp, b, ph, reqs] = await Promise.all([
          q<Row[]>(sb.from('employees').select('kind, position').eq('id', ctx.me.employee_id!)),
          rpc<Row[]>('leave_balance', { p_emp: ctx.me.employee_id, p_year: year }),
          rpc<Row[]>('ph_summary', { p_emp: ctx.me.employee_id }),
          q<Row[]>(sb.from('leave_view').select('*').eq('employee_id', ctx.me.employee_id!).order('start_date', { ascending: false }).limit(60)),
        ]);
        kind = emp[0]?.kind ?? 'barista';
        bal = b;
        const eligible = b.some((x) => x.eligible);
        const annual = b.find((x) => x.code === 'ANNUAL');
        const p = ph[0] ?? { available: 0, expired: 0, next_use_by: null };
        el.innerHTML = `<div class="bal-grid">
            ${eligible && annual ? `<div class="bal"><small>Annual leave ${year}</small><b>${annual.remaining}</b><small>of ${annual.entitlement} left · ${annual.pending} waiting</small></div>` : ''}
            ${kind === 'barista' ? `<div class="bal"><small>PH days</small><b>${p.available}</b><small>${p.next_use_by ? `Use 1 by ${esc(dayLabel(p.next_use_by))}` : 'Earned by working a public holiday'}${p.expired ? ` · ${p.expired} expired` : ''}</small></div>` : ''}
          </div>
          ${!eligible ? `<p class="muted small">Leave is for Captain, Full-Time and head office staff.${kind === 'barista' ? ' You can still use PH days.' : ''}</p>` : ''}
          <button class="btn primary block mt" data-new>${icon('plus')}Request leave</button>
          <h3 class="psec">My requests</h3>
          <div class="plist">${reqs.length ? reqs.map((r) => `<button class="prow click btnrow" data-id="${r.id}"><div><b>${esc(r.type_name)}</b><small>${esc(dateRange(r.start_date, r.end_date))} · ${r.days} day${r.days == 1 ? '' : 's'}</small>
            ${r.decision_note ? `<small class="note-t">Note: ${esc(r.decision_note)}</small>` : ''}</div><div class="r">${statusPill(r.status, true, r.step)}</div></button>`).join('') : empty('No leave yet.')}</div>
          ${eligible ? `<details class="mt small muted"><summary>Other leave types</summary><ul>${b.filter((x) => x.code !== 'ANNUAL' && !x.ph).map((x) => `<li>${esc(x.name)}${x.entitlement != null ? `: ${x.remaining} of ${x.entitlement} left` : ''}${x.paid ? '' : ' (unpaid)'}${x.doc_required ? ' · document needed' : ''}</li>`).join('')}</ul></details>` : ''}`;
        el.querySelector('[data-new]')!.addEventListener('click', () => form(null, null));
        el.querySelectorAll<HTMLElement>('[data-id]').forEach((x) => x.addEventListener('click', () => detail(reqs.find((r) => r.id === x.dataset.id)!)));
      } catch (e) { fail(el, e); }
    }

    function types() {
      const eligible = bal.some((x) => x.eligible);
      return bal.filter((t) => (t.ph ? kind === 'barista' : eligible));
    }

    /** New request, edit a draft (r) or correct an approved leave (corrects). */
    function form(r: Row | null, corrects: Row | null) {
      const list = types();
      if (!list.length) return toast('You have no leave types you can use.', 'bad');
      const src = r ?? corrects;
      let docs: string[] = r?.doc_paths ?? [];
      const m = modal(corrects ? 'Change approved leave' : r ? 'Edit draft' : 'Request leave', `<form class="form">
        ${corrects ? `<div class="note warn">Your current leave (${esc(dateRange(corrects.start_date, corrects.end_date))}) stays approved until the change is approved.</div>` : ''}
        <label>Type<select name="type">${list.map((t) => `<option value="${t.type_id}" ${t.type_id === src?.type_id ? 'selected' : ''}>${esc(t.name)}${t.ph ? '' : t.remaining != null ? ` · ${t.remaining} left` : ''}</option>`).join('')}</select></label>
        <div class="row2"><label>From<input type="date" name="start" value="${src?.start_date ?? ''}" required></label><label>To<input type="date" name="end" value="${src?.end_date ?? ''}" required></label></div>
        <p class="small muted" data-hint></p>
        <label>Reason<textarea name="reason" rows="2" placeholder="Optional">${esc(src?.reason ?? '')}</textarea></label>
        <label>Documents (photo or PDF)<input type="file" name="docs" accept="image/*,application/pdf" multiple></label>
        <div data-docs></div>
        <div class="actions">${corrects ? '' : `<button type="button" class="btn" data-draft>Save draft</button>`}<button class="btn primary">Send</button></div></form>`);
      const f = m.el.querySelector('form')!;
      const showDocs = async () => { m.el.querySelector('[data-docs]')!.innerHTML = docs.length ? `${await thumbs(docs)}<button type="button" class="link small" data-clear>Remove documents</button>` : ''; m.el.querySelector('[data-clear]')?.addEventListener('click', () => { docs = []; showDocs(); }); };
      showDocs();
      const hint = () => {
        const t = list.find((x) => x.type_id === (f.elements.namedItem('type') as HTMLSelectElement).value);
        m.el.querySelector('[data-hint]')!.textContent = !t ? '' : [
          t.doc_required ? 'A document is needed (e.g. doctor’s letter).' : '',
          t.paid ? '' : 'Unpaid leave.',
          t.ph ? 'Uses your PH days, oldest first.' : '',
          kind === 'barista' ? 'Your rostered days off are not counted.' : 'Weekends and holidays are not counted.',
        ].filter(Boolean).join(' ');
      };
      f.addEventListener('change', hint);
      hint();
      const save = async (submit: boolean, btn: HTMLButtonElement) => {
        const fd = new FormData(f);
        busy(btn, true, submit ? 'Sending…' : 'Saving…');
        try {
          const files = (fd.getAll('docs') as File[]).filter((x) => x.size).slice(0, 4);
          if (files.length) docs = [...docs, ...(await uploadFiles(ctx, files))];
          await rpc('save_leave', {
            p_id: r?.id ?? null, p_type: fd.get('type'), p_start: fd.get('start'), p_end: fd.get('end') || fd.get('start'),
            p_reason: fd.get('reason'), p_docs: docs, p_submit: submit, p_corrects: corrects?.id ?? null,
          });
          toast(submit ? 'Sent for approval.' : 'Draft saved.');
          m.close();
          load();
        } catch (err) { toast((err as Error).message, 'bad'); busy(btn, false); }
      };
      f.addEventListener('submit', (e) => { e.preventDefault(); save(true, f.querySelector<HTMLButtonElement>('.primary')!); });
      f.querySelector<HTMLButtonElement>('[data-draft]')?.addEventListener('click', (e) => save(false, e.currentTarget as HTMLButtonElement));
    }

    async function detail(r: Row) {
      const [hist, docs] = await Promise.all([historyHtml('leave', r.id), thumbs(r.doc_paths ?? [])]);
      const today = wibDate();
      const m = modal(r.type_name, `<div class="detail">
        <div class="kv"><span>Dates</span><b>${esc(dateRange(r.start_date, r.end_date))} · ${r.days} day${r.days == 1 ? '' : 's'}</b></div>
        <div class="kv"><span>Status</span><b>${statusPill(r.status, true, r.step)}</b></div>
        ${r.status === 'submitted' && r.step === 'boss' && r.boss_name ? `<div class="kv"><span>With</span><b>${esc(r.boss_name)}, then the People team</b></div>` : ''}
        ${r.reason ? `<div class="kv"><span>Reason</span><b>${esc(r.reason)}</b></div>` : ''}
        ${r.decision_note ? `<div class="kv"><span>Note</span><b>${esc(r.decision_note)}</b></div>` : ''}
        ${docs ? `<h4>Documents</h4>${docs}` : ''}${hist}
        <div class="actions">
          ${['draft', 'submitted'].includes(r.status) ? `<button class="btn danger" data-cancel>${r.status === 'draft' ? 'Delete draft' : 'Cancel request'}</button>` : ''}
          ${r.status === 'draft' ? `<button class="btn" data-edit>Edit</button><button class="btn primary" data-send>Send</button>` : ''}
          ${r.status === 'approved' && r.end_date >= today ? `<button class="btn" data-fix>Change dates</button>` : ''}
        </div></div>`);
      m.el.querySelector('[data-cancel]')?.addEventListener('click', async () => {
        if (!confirm(r.status === 'draft' ? 'Delete this draft?' : 'Cancel this request?')) return;
        try { await rpc('cancel_leave', { p_id: r.id }); toast('Cancelled.'); m.close(); load(); } catch (e) { toast((e as Error).message, 'bad'); }
      });
      m.el.querySelector('[data-edit]')?.addEventListener('click', () => { m.close(); form(r, null); });
      m.el.querySelector('[data-fix]')?.addEventListener('click', () => { m.close(); form(null, r); });
      m.el.querySelector<HTMLButtonElement>('[data-send]')?.addEventListener('click', async (e) => {
        busy(e.currentTarget as HTMLButtonElement, true);
        try { await rpc('submit_leave', { p_id: r.id }); toast('Sent for approval.'); m.close(); load(); }
        catch (err) { toast((err as Error).message, 'bad'); busy(e.currentTarget as HTMLButtonElement, false); }
      });
    }
    load();
  },
};

// ── My Claims ───────────────────────────────────────────────────────────
const claims: Page = {
  key: 'claims', title: 'My Claims', icon: 'receipt', section: 'phone', tab: true,
  render(el, ctx) {
    let types: Row[] = [];
    async function load() {
      el.innerHTML = empty('Loading…');
      try {
        const rows = await q<Row[]>(sb.from('claims_view').select('*').eq('employee_id', ctx.me.employee_id!).order('created_at', { ascending: false }).limit(60));
        types = await q<Row[]>(sb.from('claim_types').select('*').eq('active', true).order('name'));
        const owed = rows.filter((r) => r.status === 'approved').reduce((s, r) => s + Number(r.total_approved), 0);
        el.innerHTML = `${rows.some((r) => r.status === 'store_review') ? `<div class="note warn">A claim was sent back to you. Open it, fix it and send it again.</div>` : ''}
          <button class="btn primary block" data-new>${icon('plus')}New claim</button>
          ${owed ? `<p class="small muted center">Approved and owed to you: <b>${rp(owed)}</b> (paid through payroll)</p>` : ''}
          <h3 class="psec">My claims</h3>
          <div class="plist">${rows.length ? rows.map((r) => `<button class="prow click btnrow" data-id="${r.id}"><div><b>${esc(r.title || r.number || 'Draft claim')}</b>
            <small>${r.number ? esc(r.number) + ' · ' : ''}${r.receipts} receipt${r.receipts == 1 ? '' : 's'} · ${rp(r.total_claimed)}</small>
            ${r.decision_note ? `<small class="note-t">Note: ${esc(r.decision_note)}</small>` : ''}</div>
            <div class="r">${statusPill(r.status, true, r.step)}${r.status === 'approved' ? `<small>${rp(r.total_approved)}</small>` : ''}</div></button>`).join('') : empty('No claims yet.')}</div>`;
        el.querySelector('[data-new]')!.addEventListener('click', () => editor(null));
        el.querySelectorAll<HTMLElement>('[data-id]').forEach((x) => x.addEventListener('click', () => detail(rows.find((r) => r.id === x.dataset.id)!)));
      } catch (e) { fail(el, e); }
    }

    async function editor(c: Row | null) {
      if (!types.length) return toast('No claim types are switched on.', 'bad');
      const lines: Row[] = c ? await q<Row[]>(sb.from('claim_receipts').select('*').eq('claim_id', c.id).order('sort')) : [{}];
      const stores = ctx.stores.filter((s) => !s.is_test || s.id === c?.store_id);
      const m = modal(c ? `Edit ${c.number ?? 'draft'}` : 'New claim', `<form class="form">
        ${c?.status === 'store_review' && c.decision_note ? `<div class="note warn">Sent back: ${esc(c.decision_note)}</div>` : ''}
        <label>What is it for?<input name="title" value="${esc(c?.title ?? '')}" placeholder="e.g. Milk and cups restock" required></label>
        <label>Store<select name="store"><option value="">My home store / head office</option>${stores.map((s) => `<option value="${s.id}" ${s.id === c?.store_id ? 'selected' : ''}>${esc(s.name)}</option>`).join('')}</select></label>
        <div data-lines class="form"></div>
        <button type="button" class="btn" data-add>${icon('plus')}Add another receipt</button>
        <p class="small"><b data-total></b></p>
        <div class="actions"><button type="button" class="btn" data-draft>Save draft</button><button class="btn primary">Send</button></div></form>`);
      const f = m.el.querySelector('form')!;
      const box = m.el.querySelector<HTMLElement>('[data-lines]')!;
      const photos: (string | null)[] = lines.map((l) => l.photo_path ?? null);
      const total = () => {
        const sum = [...box.querySelectorAll<HTMLInputElement>('[name=amount]')].reduce((s, i) => s + (Number(i.value) || 0), 0);
        m.el.querySelector('[data-total]')!.textContent = `Total ${rp(sum)}`;
      };
      const addLine = (l: Row) => {
        const i = box.children.length;
        const d = document.createElement('div');
        d.className = 'rcpt';
        d.innerHTML = `<div class="rcpt-h"><span>Receipt</span><button type="button" class="icon-btn" data-rm aria-label="Remove receipt">${icon('trash')}</button></div>
          <label>Type<select name="type_id">${types.map((t) => `<option value="${t.id}" ${t.id === l.type_id ? 'selected' : ''}>${esc(t.name)}${t.max_amount ? ` (max ${rp(t.max_amount)})` : ''}</option>`).join('')}</select></label>
          <div class="row2"><label>Date spent<input type="date" name="spent_on" max="${wibDate()}" value="${l.spent_on ?? wibDate()}" required></label>
          <label>Amount (Rp)<input type="number" name="amount" min="1" step="1" inputmode="numeric" value="${l.amount ?? ''}" required></label></div>
          <label>Remark<input name="remark" value="${esc(l.remark ?? '')}" placeholder="Optional"></label>
          <div class="file-pick"><label class="btn sm">${icon('camera')}<span data-plabel>${photos[i] ? 'Change photo' : 'Receipt photo'}</span><input type="file" accept="image/*" data-photo></label><span class="tiny muted" data-pstate>${photos[i] ? 'Photo added ✓' : ''}</span></div>`;
        d.dataset.i = String(i);
        box.appendChild(d);
        d.querySelector('[data-rm]')!.addEventListener('click', () => {
          if (box.querySelectorAll('.rcpt:not([hidden])').length <= 1) return toast('A claim needs at least one receipt.', 'bad');
          d.hidden = true;
          total();
        });
        d.querySelector<HTMLInputElement>('[data-photo]')!.addEventListener('change', async (e) => {
          const file = (e.target as HTMLInputElement).files?.[0];
          if (!file) return;
          const st = d.querySelector('[data-pstate]')!;
          st.textContent = 'Uploading…';
          try {
            photos[Number(d.dataset.i)] = await uploadImage('evidence', ctx.me.user_id, await shrink(file));
            st.textContent = 'Photo added ✓';
            d.querySelector('[data-plabel]')!.textContent = 'Change photo';
          } catch (err) { st.textContent = ''; toast((err as Error).message, 'bad'); }
        });
        d.addEventListener('input', total);
      };
      lines.forEach(addLine);
      total();
      m.el.querySelector('[data-add]')!.addEventListener('click', () => { photos.push(null); addLine({}); });
      const save = async (submit: boolean, btn: HTMLButtonElement) => {
        if (!f.reportValidity()) return;
        const receipts = [...box.querySelectorAll<HTMLElement>('.rcpt:not([hidden])')].map((d) => ({
          type_id: d.querySelector<HTMLSelectElement>('[name=type_id]')!.value,
          spent_on: d.querySelector<HTMLInputElement>('[name=spent_on]')!.value,
          amount: Number(d.querySelector<HTMLInputElement>('[name=amount]')!.value),
          remark: d.querySelector<HTMLInputElement>('[name=remark]')!.value,
          photo_path: photos[Number(d.dataset.i)] ?? null,
        }));
        busy(btn, true, submit ? 'Sending…' : 'Saving…');
        try {
          const fd = new FormData(f);
          const id = await rpc<string>('save_claim', { p_id: c?.id ?? null, p_store: fd.get('store') || null, p_title: fd.get('title'), p_receipts: receipts, p_submit: submit });
          let msg = 'Draft saved.';
          if (submit) {
            const [now] = await q<Row[]>(sb.from('claims').select('status, number').eq('id', id));
            msg = now?.status === 'approved' ? `${now.number} approved automatically.` : `${now?.number ?? 'Claim'} sent for approval.`;
          }
          toast(msg);
          m.close();
          load();
        } catch (err) { toast((err as Error).message, 'bad'); busy(btn, false); }
      };
      f.addEventListener('submit', (e) => { e.preventDefault(); save(true, f.querySelector<HTMLButtonElement>('.primary')!); });
      f.querySelector<HTMLButtonElement>('[data-draft]')!.addEventListener('click', (e) => save(false, e.currentTarget as HTMLButtonElement));
    }

    async function detail(c: Row) {
      const [lines, hist] = await Promise.all([
        q<Row[]>(sb.from('claim_receipts').select('*').eq('claim_id', c.id).order('sort')),
        historyHtml('claim', c.id),
      ]);
      const urls = await signedUrls('evidence', lines.map((l) => l.photo_path));
      const tname = (id: string) => types.find((t) => t.id === id)?.name ?? 'Receipt';
      const editable = ['draft', 'store_review'].includes(c.status);
      const m = modal(c.number ?? 'Draft claim', `<div class="detail">
        <div class="kv"><span>For</span><b>${esc(c.title ?? '—')}${c.store_name ? ` · ${esc(c.store_name)}` : ''}</b></div>
        <div class="kv"><span>Status</span><b>${statusPill(c.status, true, c.step)}</b></div>
        <div class="kv"><span>Total</span><b>${rp(c.total_claimed)}${c.status === 'approved' ? ` · <span class="ok-t">${rp(c.total_approved)} approved</span>` : ''}</b></div>
        ${c.decision_note ? `<div class="kv"><span>Note</span><b>${esc(c.decision_note)}</b></div>` : ''}
        <div class="plist">${lines.map((l) => `<div class="prow"><div><b>${esc(tname(l.type_id))}</b><small>${esc(dayLabel(l.spent_on))}${l.remark ? ` · ${esc(l.remark)}` : ''}</small></div>
          <div class="r"><b>${rp(l.amount)}</b>${l.line_status === 'approved' && Number(l.approved_amount) !== Number(l.amount) ? `<small class="ok-t">${rp(l.approved_amount)} approved</small>` : l.line_status === 'rejected' ? pill('rejected', 'Rejected') : ''}
          ${urls[l.photo_path] ? `<a class="thumb" href="${esc(urls[l.photo_path])}" target="_blank" rel="noopener"><img src="${esc(urls[l.photo_path])}" alt="Receipt"></a>` : ''}</div></div>`).join('')}</div>
        ${hist}
        <div class="actions">
          ${['draft', 'store_review', 'submitted'].includes(c.status) ? `<button class="btn danger" data-cancel>${c.status === 'draft' ? 'Delete draft' : 'Cancel claim'}</button>` : ''}
          ${editable ? `<button class="btn primary" data-edit>${c.status === 'store_review' ? 'Fix and send again' : 'Edit and send'}</button>` : ''}
        </div></div>`);
      m.el.querySelector('[data-cancel]')?.addEventListener('click', async () => {
        if (!confirm('Cancel this claim?')) return;
        try { await rpc('cancel_claim', { p_id: c.id }); toast('Cancelled.'); m.close(); load(); } catch (e) { toast((e as Error).message, 'bad'); }
      });
      m.el.querySelector('[data-edit]')?.addEventListener('click', () => { m.close(); editor(c); });
    }
    load();
  },
};

// ── Approvals (Area Managers, People team, and department leaders) ──────
const approvals: Page = {
  key: 'approvals', title: 'Approvals', icon: 'inbox', section: 'phone',
  render(el, ctx) {
    async function load() {
      el.innerHTML = empty('Loading…');
      try {
        const [lv, cl, team] = await Promise.all([
          q<Row[]>(sb.from('leave_view').select('*').eq('can_decide', true).order('start_date')),
          q<Row[]>(sb.from('claims_view').select('*').eq('can_decide', true).order('submitted_at')),
          rpc<Row[]>('attendance_days', { p_from: wibDate(), p_to: wibDate() }).catch(() => [] as Row[]),
        ]);
        const mates = team.filter((r) => r.employee_id !== ctx.me.employee_id && r.kind === 'ho');
        el.innerHTML = `<h3 class="psec">Leave · ${lv.length}</h3>
          <div class="plist">${lv.length ? lv.map((r) => `<button class="prow click btnrow" data-l="${r.id}"><div><b>${esc(r.full_name)}</b><small>${esc(r.type_name)} · ${esc(r.store_name ?? 'Head office')}</small></div>
            <div class="r"><b>${esc(dateRange(r.start_date, r.end_date))}</b><small>${r.days} day${r.days == 1 ? '' : 's'}</small></div></button>`).join('') : empty('No leave waiting.')}</div>
          <h3 class="psec">Claims · ${cl.length}</h3>
          <div class="plist">${cl.length ? cl.map((c) => `<button class="prow click btnrow" data-c="${c.id}"><div><b>${esc(c.full_name)}</b><small>${esc(c.number)} · ${esc(c.title ?? '')}</small></div>
            <div class="r"><b>${rp(c.total_claimed)}</b><small>${c.receipts} receipt${c.receipts == 1 ? '' : 's'}</small></div></button>`).join('') : empty('No claims waiting.')}</div>
          ${mates.length ? `<h3 class="psec">Team attendance today</h3><div class="plist">${mates.map((r) => `<div class="prow"><div><b>${esc(r.full_name)}</b>
            <small>${r.in_at ? `In ${wibTime(r.in_at)} · ${esc(r.in_place ?? '')}` : 'Not clocked in'}${r.out_at ? ` · out ${wibTime(r.out_at)}` : ''}</small></div><div class="r">${pill(r.status)}</div></div>`).join('')}</div>` : ''}`;
        const done = () => { badgesChanged(); load(); };
        el.querySelectorAll<HTMLElement>('[data-l]').forEach((b) => b.addEventListener('click', () => openLeave(b.dataset.l!, done)));
        el.querySelectorAll<HTMLElement>('[data-c]').forEach((b) => b.addEventListener('click', () => openClaim(b.dataset.c!, done)));
      } catch (e) { fail(el, e); }
    }
    load();
  },
};

export const REQUEST_PAGES = [leave, claims, approvals];
