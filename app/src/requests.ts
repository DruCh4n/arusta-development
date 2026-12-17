// Shared leave & claim detail views, used by the web pages and the phone Approvals page.
import { sb, q, rpc, signedUrls, dayLabel, wibDateTime, type Row } from './supa';
import { esc, pill, modal, toast, ask, busy } from './ui';

export const rp = (n: number | string | null | undefined) =>
  n == null || n === '' ? '—' : 'Rp ' + new Intl.NumberFormat('id-ID').format(Number(n));

const STEP: Record<string, string> = { am: 'Area Manager', boss: 'Direct boss', pt: 'People team' };
export const stepName = (s: string | null) => (s ? STEP[s] ?? s : '');

const LEAVE_TONE: Record<string, string> = { draft: 'Draft', submitted: 'Waiting', approved: 'Approved', rejected: 'Rejected', cancelled: 'Cancelled', store_review: 'Sent back' };
const WHO: Record<string, string> = { am: 'Area Manager', boss: 'your boss', pt: 'People team' };
export const statusPill = (s: string, staff = false, step: string | null = null) => {
  const tone = s === 'submitted' ? 'waiting' : s === 'store_review' ? 'pending' : s === 'cancelled' ? 'withdrawn' : s === 'draft' ? 'Scheduled' : s;
  const label = staff && s === 'submitted' && step ? `Waiting for ${WHO[step] ?? 'approval'}` : LEAVE_TONE[s] ?? s;
  return pill(tone, label);
};

export const dateRange = (a: string, b: string) =>
  a === b ? dayLabel(a, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' })
    : `${dayLabel(a, { day: 'numeric', month: 'short' })} – ${dayLabel(b, { day: 'numeric', month: 'short', year: 'numeric' })}`;

export async function historyHtml(entity: string, id: string) {
  const rows = await rpc<Row[]>('request_history', { p_entity: entity, p_id: id });
  const verb: Record<string, string> = { submitted: 'Sent', approved: 'Approved', rejected: 'Rejected', cancelled: 'Cancelled', skipped: 'Skipped', sent_back: 'Sent back to store', replaced: 'Replaced', accepted: 'Accepted by colleague', declined: 'Declined by colleague', created: 'Created', applied: 'Applied', superseded: 'Superseded', ended: 'Ended', revoked: 'Revoked', restored: 'Back in force', ticked: 'Ticked', unticked: 'Unticked', reopened: 'Reopened', cleared: 'Cleared' };
  return rows.length ? `<h4>History</h4><ol class="hist">${rows.map((h) => `<li><b>${esc(verb[h.action] ?? h.action)}</b>${h.step ? ` <span class="muted">(${esc(stepName(h.step))} step)</span>` : ''} · ${esc(h.actor_name)} · <span class="muted">${wibDateTime(h.at)}</span>${h.note ? `<div class="small">${esc(h.note)}</div>` : ''}</li>`).join('')}</ol>` : '';
}

// ── Leave ───────────────────────────────────────────────────────────────
export async function openLeave(id: string, onDone: () => void) {
  const [r] = await q<Row[]>(sb.from('leave_view').select('*').eq('id', id));
  if (!r) return toast('Request not found.', 'bad');
  const [hist, urls, bal] = await Promise.all([
    historyHtml('leave', id),
    signedUrls('evidence', r.doc_paths ?? []),
    rpc<Row[]>('leave_balance', { p_emp: r.employee_id, p_year: Number(r.start_date.slice(0, 4)) }).catch(() => [] as Row[]),
  ]);
  const b = bal.find((x) => x.type_id === r.type_id);
  const m = modal(`${r.full_name} · ${r.type_name}`, `<div class="detail">
    <div class="kv"><span>Dates</span><b>${esc(dateRange(r.start_date, r.end_date))} · ${r.days} day${r.days == 1 ? '' : 's'}</b></div>
    <div class="kv"><span>Person</span><b>${esc(r.emp_position)}${r.store_name ? ` · ${esc(r.store_name)}` : ''}</b></div>
    <div class="kv"><span>Status</span><b>${statusPill(r.status)}${r.status === 'submitted' ? ` <span class="muted small">at ${esc(stepName(r.step))}${r.boss_name && r.step === 'boss' ? ` (${esc(r.boss_name)})` : ''}</span>` : ''}</b></div>
    <div class="kv"><span>Paid</span><b>${r.paid ? 'Yes' : 'No (unpaid)'}</b></div>
    ${b ? `<div class="kv"><span>Balance ${esc(r.start_date.slice(0, 4))}</span><b>${b.remaining == null ? 'No limit' : `${b.remaining} left`} · ${b.used} used · ${b.pending} waiting</b></div>` : ''}
    ${r.reason ? `<div class="kv"><span>Reason</span><b>${esc(r.reason)}</b></div>` : ''}
    ${r.corrects_id ? `<div class="note warn">This is a correction of an approved leave. Approving it replaces the original.</div>` : ''}
    ${(r.doc_paths ?? []).length ? `<h4>Documents</h4><div class="thumbs big">${r.doc_paths.map((p: string) => urls[p] ? `<a class="thumb" href="${esc(urls[p])}" target="_blank" rel="noopener"><img src="${esc(urls[p])}" alt="Document"></a>` : '').join('')}</div>` : ''}
    ${r.decision_note ? `<div class="kv"><span>Note</span><b>${esc(r.decision_note)}</b></div>` : ''}
    ${hist}
    ${r.can_decide ? `<div class="actions"><button class="btn" data-no>Reject</button><button class="btn primary" data-ok>${r.step === 'boss' ? 'Approve' : 'Approve'}</button></div>` : ''}
  </div>`, { wide: true });
  m.el.querySelector('[data-ok]')?.addEventListener('click', async (e) => {
    busy(e.currentTarget as HTMLButtonElement, true);
    try { await rpc('decide_leave', { p_id: id, p_approve: true, p_note: null }); toast('Approved.'); m.close(); onDone(); }
    catch (err) { toast((err as Error).message, 'bad'); busy(e.currentTarget as HTMLButtonElement, false); }
  });
  m.el.querySelector('[data-no]')?.addEventListener('click', async () => {
    const note = await ask('Reject leave', 'Note for the person (required)', { required: true, ok: 'Reject' });
    if (note === null) return;
    try { await rpc('decide_leave', { p_id: id, p_approve: false, p_note: note }); toast('Rejected.'); m.close(); onDone(); }
    catch (err) { toast((err as Error).message, 'bad'); }
  });
}

// ── Claims ──────────────────────────────────────────────────────────────
export async function openClaim(id: string, onDone: () => void) {
  const [[c], lines, types] = await Promise.all([
    q<Row[]>(sb.from('claims_view').select('*').eq('id', id)),
    q<Row[]>(sb.from('claim_receipts').select('*').eq('claim_id', id).order('sort')),
    q<Row[]>(sb.from('claim_types').select('*')),
  ]);
  if (!c) return toast('Claim not found.', 'bad');
  const [hist, urls] = await Promise.all([historyHtml('claim', id), signedUrls('evidence', lines.map((l) => l.photo_path))]);
  const decide = !!c.can_decide;
  const tname = (t: string) => types.find((x) => x.id === t)?.name ?? '';
  const m = modal(`${c.number} · ${c.full_name}`, `<div class="detail">
    <div class="kv"><span>Claim</span><b>${esc(c.title ?? '—')}${c.store_name ? ` · ${esc(c.store_name)}` : ''}</b></div>
    <div class="kv"><span>Status</span><b>${statusPill(c.status)}${c.status === 'submitted' ? ` <span class="muted small">at ${esc(stepName(c.step))}</span>` : ''}</b></div>
    <div class="kv"><span>Total</span><b>${rp(c.total_claimed)} claimed${c.status === 'approved' ? ` · <span class="ok-t">${rp(c.total_approved)} approved (owed, paid through payroll)</span>` : ''}</b></div>
    ${c.decision_note ? `<div class="kv"><span>Note</span><b>${esc(c.decision_note)}</b></div>` : ''}
    <table class="tbl compact lines"><thead><tr>${decide ? '<th></th>' : ''}<th>Receipt</th><th>Date</th><th class="r">Claimed</th><th class="r">${decide ? 'Approve' : 'Approved'}</th><th>Photo</th></tr></thead><tbody>
    ${lines.map((l) => `<tr data-line="${l.id}">
      ${decide ? `<td><input type="checkbox" data-tick checked aria-label="Approve this receipt"></td>` : ''}
      <td><b>${esc(tname(l.type_id))}</b>${l.remark ? `<div class="tiny muted">${esc(l.remark)}</div>` : ''}</td>
      <td class="nowrap">${esc(dayLabel(l.spent_on))}</td>
      <td class="r nowrap">${rp(l.amount)}</td>
      <td class="r">${decide ? `<input type="number" min="1" max="${l.amount}" step="1000" value="${l.approved_amount ?? l.amount}" data-amt class="amt">` : l.line_status === 'pending' ? '—' : l.line_status === 'rejected' ? pill('rejected', 'Rejected') : rp(l.approved_amount)}</td>
      <td>${urls[l.photo_path] ? `<a class="thumb" href="${esc(urls[l.photo_path])}" target="_blank" rel="noopener"><img src="${esc(urls[l.photo_path])}" alt="Receipt photo"></a>` : '<span class="muted tiny">None</span>'}</td></tr>`).join('')}
    </tbody></table>
    ${hist}
    ${decide ? `<p class="muted small">Untick a receipt to reject it, or lower the amount to approve less than claimed.</p>
      <div class="actions"><button class="btn" data-back>Send back to store</button><button class="btn danger" data-rej>Reject all</button><button class="btn primary" data-ok>Approve ticked</button></div>` : ''}
  </div>`, { wide: true });
  if (!decide) return;
  m.el.querySelectorAll<HTMLInputElement>('[data-tick]').forEach((t) => t.addEventListener('change', () => {
    const amt = t.closest('tr')!.querySelector<HTMLInputElement>('[data-amt]')!;
    amt.disabled = !t.checked;
  }));
  const run = async (action: string, lines: Row[] | null, note: string | null) => {
    try { await rpc('decide_claim', { p_id: id, p_action: action, p_lines: lines, p_note: note }); toast(action === 'approve' ? 'Claim decided.' : action === 'reject' ? 'Claim rejected.' : 'Sent back to the store.'); m.close(); onDone(); }
    catch (err) { toast((err as Error).message, 'bad'); }
  };
  m.el.querySelector('[data-ok]')!.addEventListener('click', async () => {
    const ls = [...m.el.querySelectorAll<HTMLTableRowElement>('tr[data-line]')].map((tr) => ({
      id: tr.dataset.line, approve: tr.querySelector<HTMLInputElement>('[data-tick]')!.checked,
      amount: Number(tr.querySelector<HTMLInputElement>('[data-amt]')!.value) || null,
    }));
    let note: string | null = null;
    if (ls.every((l) => !l.approve)) {
      note = await ask('Reject every receipt', 'Note for the person (required)', { required: true, ok: 'Reject' });
      if (note === null) return;
    }
    run('approve', ls, note);
  });
  m.el.querySelector('[data-rej]')!.addEventListener('click', async () => {
    const note = await ask('Reject claim', 'Note for the person (required)', { required: true, ok: 'Reject all' });
    if (note !== null) run('reject', null, note);
  });
  m.el.querySelector('[data-back]')!.addEventListener('click', async () => {
    const note = await ask('Send back to store', 'What should they fix? (required)', { required: true, ok: 'Send back' });
    if (note !== null) run('send_back', null, note);
  });
}
