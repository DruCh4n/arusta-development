// Phase 4a phone pages: My Data (self-service updates + documents) and Assets (take / return).
import { sb, q, rpc, wibDateTime, signedUrls, type Row } from '../supa';
import { esc, icon, pill, toast, fail, empty, busy } from '../ui';
import { shrink } from './camera';
import type { Page } from '../web/pages';
import { FIELD_LABEL, fieldLabel } from '../web/people';

const DOC_KINDS = ['KTP', 'KK', 'NPWP card', 'BPJS card', 'Bank book', 'Diploma', 'Health certificate', 'Other'];
const ST: Record<string, string> = { pending: 'Waiting for People team', approved: 'Approved', rejected: 'Rejected', cancelled: 'Cancelled' };

// ── My Data ─────────────────────────────────────────────────────────────
const myData: Page = {
  key: 'data', title: 'My Data', icon: 'idcard', section: 'phone',
  async render(el, ctx) {
    el.innerHTML = empty('Loading…');
    try {
      const [[e], reqs, docs] = await Promise.all([
        q<Row[]>(sb.from('employees').select('*').eq('id', ctx.me.employee_id!)),
        rpc<Row[]>('data_changes_list', { p_mine: true }),
        q<Row[]>(sb.from('employee_documents').select('*').eq('employee_id', ctx.me.employee_id!).order('uploaded_at', { ascending: false })),
      ]);
      const pending = new Map(reqs.filter((r) => r.status === 'pending').map((r) => [r.field, r]));
      const urls = await signedUrls('documents', docs.map((d) => d.path));
      const input = (k: string) => `<label>${esc(FIELD_LABEL[k])}
        ${k === 'address' ? `<textarea name="${k}" rows="2">${esc(e[k] ?? '')}</textarea>` : `<input name="${k}" ${k === 'birth_date' ? 'type="date"' : k.includes('phone') ? 'type="tel"' : ''} value="${esc(e[k] ?? '')}">`}
        ${pending.has(k) ? `<small class="warn-t">Waiting: “${esc(pending.get(k)!.new_value ?? 'empty')}”</small>` : ''}</label>`;
      el.innerHTML = `<form class="pcard form" data-f><h3>My details</h3>
          <p class="muted small">Changes go to the People team, who approve each one. Your record changes once approved.</p>
          ${['phone', 'address', 'birth_date', 'nik', 'emergency_name', 'emergency_phone', 'bank_name', 'bank_account', 'npwp', 'bpjs_kes', 'bpjs_tk'].map(input).join('')}
          <button class="btn primary block">Send changes</button></form>
        <div class="pcard"><h3>Documents</h3>
          <p class="muted small">A document you have never uploaded is saved straight away. Replacing one needs approval.</p>
          <div class="plist">${DOC_KINDS.filter((k) => k !== 'Other').map((k) => {
            const d = docs.find((x) => x.kind === k);
            const w = pending.get('doc:' + k);
            return `<div class="prow"><div><b>${esc(k)}</b><small>${d ? `Uploaded ${esc(wibDateTime(d.uploaded_at))}${urls[d.path] ? ` · <a href="${urls[d.path]}" target="_blank" rel="noopener">View</a>` : ''}` : '<span class="warn-t">Missing</span>'}${w ? ' · replacement waiting' : ''}</small></div>
              <div class="r"><label class="btn sm">${icon(d ? 'refresh' : 'plus')}${d ? 'Replace' : 'Upload'}<input type="file" accept="image/*,application/pdf" data-doc="${esc(k)}" hidden></label></div></div>`;
          }).join('')}</div></div>
        <h3 class="psec">My requests</h3>
        <div class="plist">${reqs.length ? reqs.map((r) => `<div class="prow"><div><b>${esc(fieldLabel(r.field))}</b><small>${r.field.startsWith('doc:') ? 'New file' : `${esc(r.old_value ?? 'empty')} → ${esc(r.new_value ?? 'empty')}`}</small>
            ${r.decision_note ? `<small>${esc(r.decision_note)}</small>` : ''}</div>
            <div class="r">${pill(r.status, ST[r.status] ?? r.status)}${r.status === 'pending' ? `<button class="btn sm" data-cancel="${r.id}">Cancel</button>` : ''}</div></div>`).join('') : empty('No requests yet.')}</div>`;
      const form = el.querySelector<HTMLFormElement>('[data-f]')!;
      form.addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const f = new FormData(form);
        const changes: Record<string, string> = {};
        for (const [k, v] of f.entries()) if (String(v).trim() !== String(e[k] ?? '')) changes[k] = String(v).trim();
        if (!Object.keys(changes).length) return toast('Nothing changed.', 'bad');
        const btn = form.querySelector('button');
        busy(btn, true);
        try {
          const n = await rpc<number>('request_data_change', { p_changes: changes });
          toast(n ? `${n} change${n === 1 ? '' : 's'} sent to the People team.` : 'Nothing changed.');
          myData.render(el, ctx, new URLSearchParams());
        } catch (err) { toast((err as Error).message, 'bad'); busy(btn, false); }
      });
      el.querySelectorAll<HTMLInputElement>('[data-doc]').forEach((inp) => inp.addEventListener('change', async () => {
        const file = inp.files?.[0];
        if (!file) return;
        try {
          const blob = file.type.startsWith('image/') ? await shrink(file, 1600, 0.85) : file;
          const ext = file.type === 'application/pdf' ? 'pdf' : 'jpg';
          const path = `${ctx.me.user_id}/docs/${Date.now()}.${ext}`;
          const up = await sb.storage.from('documents').upload(path, blob, { contentType: file.type === 'application/pdf' ? 'application/pdf' : 'image/jpeg' });
          if (up.error) throw new Error(up.error.message);
          const res = await rpc<string>('add_my_document', { p_kind: inp.dataset.doc, p_path: path });
          toast(res === 'saved' ? 'Document saved.' : 'Sent to the People team for approval.');
          myData.render(el, ctx, new URLSearchParams());
        } catch (err) { toast((err as Error).message, 'bad'); }
      }));
      el.querySelectorAll<HTMLButtonElement>('[data-cancel]').forEach((b) => b.addEventListener('click', async () => {
        try { await rpc('cancel_data_change', { p_id: b.dataset.cancel }); toast('Cancelled.'); myData.render(el, ctx, new URLSearchParams()); }
        catch (err) { toast((err as Error).message, 'bad'); }
      }));
    } catch (err) { fail(el, err); }
  },
};

// ── Assets ──────────────────────────────────────────────────────────────
const assets: Page = {
  key: 'assets', title: 'Assets', icon: 'box', section: 'phone',
  async render(el, ctx) {
    el.innerHTML = empty('Loading…');
    try {
      const [all, reqs] = await Promise.all([
        q<Row[]>(sb.from('assets').select('id, tag, name, category, status, holder_id').in('status', ['available', 'assigned']).order('category').order('name')),
        rpc<Row[]>('asset_requests_list', { p_mine: true }),
      ]);
      const mine = all.filter((a) => a.holder_id === ctx.me.employee_id);
      const free = all.filter((a) => a.status === 'available');
      const waiting = new Set(reqs.filter((r) => r.status === 'pending').map((r) => r.asset_id));
      el.innerHTML = `<h3 class="psec">With me</h3>
        <div class="plist">${mine.length ? mine.map((a) => `<div class="prow"><div><b>${esc(a.name)}</b><small>${esc(a.tag)} · ${esc(a.category)}</small></div>
          <div class="r">${waiting.has(a.id) ? pill('pending', 'Return waiting') : `<button class="btn sm" data-ret="${a.id}">Return</button>`}</div></div>`).join('') : empty('You hold no company items.')}</div>
        <h3 class="psec">Available to take</h3>
        <div class="plist">${free.length ? free.map((a) => `<div class="prow"><div><b>${esc(a.name)}</b><small>${esc(a.tag)} · ${esc(a.category)}</small></div>
          <div class="r">${waiting.has(a.id) ? pill('pending', 'Requested') : `<button class="btn sm" data-take="${a.id}">Request</button>`}</div></div>`).join('') : empty('Nothing available right now.')}</div>
        <h3 class="psec">My requests</h3>
        <div class="plist">${reqs.length ? reqs.map((r) => `<div class="prow"><div><b>${r.kind === 'take' ? 'Take' : 'Return'} · ${esc(r.asset_name)}</b><small>${esc(r.tag)} · ${wibDateTime(r.created_at)}${r.decision_note ? ` · ${esc(r.decision_note)}` : ''}</small></div>
          <div class="r">${pill(r.status, r.status === 'pending' ? 'Waiting' : ST[r.status] ?? r.status)}${r.status === 'pending' ? `<button class="btn sm" data-cancel="${r.id}">Cancel</button>` : ''}</div></div>`).join('') : empty('No requests yet.')}</div>`;
      const again = () => assets.render(el, ctx, new URLSearchParams());
      const ask = async (id: string, kind: 'take' | 'return', b: HTMLButtonElement) => {
        const note = prompt(kind === 'take' ? 'What do you need it for? (optional)' : 'Anything to note about its condition? (optional)');
        if (note === null) return;
        busy(b, true);
        try { await rpc('request_asset', { p_asset: id, p_kind: kind, p_note: note }); toast('Request sent.'); again(); }
        catch (err) { toast((err as Error).message, 'bad'); busy(b, false); }
      };
      el.querySelectorAll<HTMLButtonElement>('[data-take]').forEach((b) => b.addEventListener('click', () => ask(b.dataset.take!, 'take', b)));
      el.querySelectorAll<HTMLButtonElement>('[data-ret]').forEach((b) => b.addEventListener('click', () => ask(b.dataset.ret!, 'return', b)));
      el.querySelectorAll<HTMLButtonElement>('[data-cancel]').forEach((b) => b.addEventListener('click', async () => {
        try { await rpc('cancel_asset_request', { p_id: b.dataset.cancel }); toast('Cancelled.'); again(); } catch (err) { toast((err as Error).message, 'bad'); }
      }));
    } catch (err) { fail(el, err); }
  },
};

export const PEOPLE_PHONE_PAGES: Page[] = [myData, assets];
