import { sb, q, type Row } from '../supa';
import { esc, icon, fail, toast, modal, busy, empty } from '../ui';
import type { Page } from '../web/pages';
import { posStores, SHOP_TYPES, photoUrl } from './common';
import { shrink } from '../m/camera';

export const posSettingsPage: Page = {
  key: 'pos-settings', title: 'Shop Settings', icon: 'store', section: 'Setup', area: 'pos',
  render(el, ctx) {
    const editable = ['admin', 'ops_head'].includes(ctx.me.people_role);
    el.innerHTML = `<div class="grid2 pos-set"><div data-stores>${empty('Loading…')}</div><div class="card" data-company></div></div>`;
    const storesEl = el.querySelector<HTMLElement>('[data-stores]')!;
    const compEl = el.querySelector<HTMLElement>('[data-company]')!;

    async function load() {
      try {
        const [stores, rows] = await Promise.all([posStores(ctx), q<Row[]>(sb.from('pos_settings').select('*'))]);
        const s = rows[0] ?? {};
        const pays: [string, string][] = [['pay_cash', 'Cash'], ['pay_qris', 'QRIS'], ['pay_transfer', 'Bank transfer'], ['pay_card', 'Debit / credit card']];
        const dis = editable ? '' : 'disabled';
        compEl.innerHTML = `<h2>All shops</h2><form class="form" data-form>
          <label>Business name on receipts<input name="business_name" value="${esc(s.business_name ?? '')}" required maxlength="60" ${dis}></label>
          <div class="row3"><label>Tax name<input name="tax_name" value="${esc(s.tax_name ?? '')}" required maxlength="12" ${dis}></label>
            <label>Tax %<input name="tax_pct" type="number" min="0" max="30" step="0.01" value="${esc(s.tax_pct ?? 0)}" ${dis}></label>
            <label>Service charge %<input name="service_pct" type="number" min="0" max="20" step="0.01" value="${esc(s.service_pct ?? 0)}" ${dis}></label></div>
          <label class="chk"><input type="checkbox" name="prices_include_tax" ${s.prices_include_tax ? 'checked' : ''} ${dis}> Menu prices already include tax</label>
          <label>Round totals to<select name="rounding" class="sel" ${dis}>${[1, 100, 500, 1000].map((r) => `<option value="${r}" ${Number(s.rounding) === r ? 'selected' : ''}>${r === 1 ? 'No rounding' : `Nearest Rp ${r.toLocaleString('id-ID')}`}</option>`).join('')}</select></label>
          <div><div class="lbl">Payment methods</div><div class="chk-row">${pays.map(([k, l]) => `<label class="chk"><input type="checkbox" name="${k}" ${s[k] ? 'checked' : ''} ${dis}> ${l}</label>`).join('')}</div></div>
          <label>Bank transfer details shown on the till<textarea name="transfer_note" rows="2" maxlength="300" placeholder="Bank, account number and account name" ${dis}>${esc(s.transfer_note ?? '')}</textarea></label>
          <label>Receipt footer<input name="receipt_footer" value="${esc(s.receipt_footer ?? '')}" maxlength="200" ${dis}></label>
          ${editable ? `<div class="actions left"><button class="btn primary">Save</button></div>` : '<p class="muted small">Only an Admin or Ops Head can change these.</p>'}
        </form>`;
        compEl.querySelector('form')!.addEventListener('submit', async (e) => {
          e.preventDefault();
          const f = new FormData(e.target as HTMLFormElement);
          const btn = compEl.querySelector<HTMLButtonElement>('button.primary');
          if (!pays.some(([k]) => f.get(k))) return toast('Keep at least one payment method on.', 'bad');
          busy(btn, true, 'Saving…');
          try {
            const rowsUpd = await q<Row[]>(sb.from('pos_settings').update({
              business_name: String(f.get('business_name')).trim(), tax_name: String(f.get('tax_name')).trim(),
              tax_pct: Number(f.get('tax_pct') || 0), service_pct: Number(f.get('service_pct') || 0),
              prices_include_tax: !!f.get('prices_include_tax'), rounding: Number(f.get('rounding')),
              receipt_footer: String(f.get('receipt_footer')).trim(), transfer_note: String(f.get('transfer_note') ?? '').trim(),
              ...Object.fromEntries(pays.map(([k]) => [k, !!f.get(k)])),
            }).eq('id', true).select('id'));
            if (!rowsUpd.length) throw new Error('You are not allowed to change this.');
            toast('Shop settings saved.');
          } catch (err) { toast((err as Error).message, 'bad'); }
          busy(btn, false);
        });

        storesEl.innerHTML = `<div class="card flush"><table class="tbl"><thead><tr><th>Shop</th><th>Type</th><th>POS</th><th>Tax</th><th>Receipt line</th><th></th></tr></thead><tbody>
          ${stores.map((x) => {
            const p = x.settings;
            return `<tr><td><b>${esc(x.name)}</b> <span class="shop-code">${esc(x.code)}</span>${x.is_test ? ' <span class="pill warn">Practice</span>' : ''}</td>
              <td>${esc(SHOP_TYPES[p?.shop_type ?? ''] ?? '—')}</td>
              <td>${p?.enabled ? '<span class="pill ok">On</span>' : '<span class="pill muted">Off</span>'}</td>
              <td>${p?.tax_pct != null ? `${Number(p.tax_pct)}%` : `<span class="muted">${Number(s.tax_pct ?? 0)}% (all shops)</span>`}</td>
              <td class="small">${esc(p?.receipt_header ?? '')}</td>
              <td class="r">${editable ? `<button class="btn sm" data-edit="${x.id}">${icon('edit')}Edit</button>` : ''}</td></tr>`;
          }).join('')}</tbody></table></div>
          <p class="muted small">Shops come from Stores &amp; Locations in HR. Add or rename a store there.</p>`;
        storesEl.querySelectorAll<HTMLButtonElement>('[data-edit]').forEach((b) => b.addEventListener('click', () => {
          const x = stores.find((y) => y.id === b.dataset.edit)!;
          editStore(x, x.settings, Number(s.tax_pct ?? 0));
        }));
      } catch (e) { fail(storesEl, e); }
    }

    function editStore(store: Row, p: Row | null, companyTax: number) {
      const m = modal(`POS at ${store.name}`, `<form class="form">
        <label class="chk"><input type="checkbox" name="enabled" ${p?.enabled ? 'checked' : ''}> POS on for this shop</label>
        <label>Shop type<select name="shop_type" class="sel">${Object.entries(SHOP_TYPES).map(([k, l]) => `<option value="${k}" ${(p?.shop_type ?? 'cafe') === k ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
        <label>Receipt line (address, phone)<input name="receipt_header" value="${esc(p?.receipt_header ?? '')}" maxlength="200"></label>
        <label>Tax % for this shop<input name="tax_pct" type="number" min="0" max="30" step="0.01" value="${p?.tax_pct ?? ''}" placeholder="Empty = ${companyTax}% like all shops"></label>
        <p class="muted small">Optical shops usually charge VAT (11%) instead of restaurant tax.</p>
        <div><div class="lbl">QRIS code for this shop</div><div class="qris-edit"><div data-qr>${p?.qris_path ? `<img src="${photoUrl(p.qris_path)}" alt="QRIS" class="qris-img sm">` : '<span class="muted small">None yet</span>'}</div>
          <label class="btn sm">${icon('camera')}Upload picture<input type="file" accept="image/*" data-qrfile hidden></label>
          <button type="button" class="btn sm" data-noqr ${p?.qris_path ? '' : 'hidden'}>Remove</button></div>
          <p class="muted tiny">The QRIS picture from your bank or payment provider. The till shows it when the customer pays by QRIS.</p></div>
        <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Save</button></div></form>`);
      let qris: string | null = p?.qris_path ?? null;
      const qrBox = m.el.querySelector<HTMLElement>('[data-qr]')!;
      const noQr = m.el.querySelector<HTMLButtonElement>('[data-noqr]')!;
      noQr.addEventListener('click', () => { qris = null; noQr.hidden = true; qrBox.innerHTML = '<span class="muted small">None</span>'; });
      m.el.querySelector<HTMLInputElement>('[data-qrfile]')!.addEventListener('change', async (e) => {
        const file = (e.target as HTMLInputElement).files?.[0];
        if (!file) return;
        try {
          const blob = await shrink(file, 900, 0.9);
          const path = `qris/${crypto.randomUUID()}.jpg`;
          const { error } = await sb.storage.from('pos-products').upload(path, blob, { contentType: 'image/jpeg' });
          if (error) throw new Error(error.message);
          qris = path; noQr.hidden = false;
          qrBox.innerHTML = `<img src="${photoUrl(path)}" alt="QRIS" class="qris-img sm">`;
        } catch (err) { toast((err as Error).message, 'bad'); }
      });
      m.el.querySelector('form')!.addEventListener('submit', async (e) => {
        e.preventDefault();
        const f = new FormData(e.target as HTMLFormElement);
        const tax = String(f.get('tax_pct') ?? '').trim();
        try {
          await q(sb.from('pos_store_settings').upsert({
            store_id: store.id, enabled: !!f.get('enabled'), shop_type: String(f.get('shop_type')),
            receipt_header: String(f.get('receipt_header')).trim() || null, tax_pct: tax === '' ? null : Number(tax), qris_path: qris,
          }));
          if (p?.qris_path && p.qris_path !== qris) sb.storage.from('pos-products').remove([p.qris_path]).catch(() => {});
          toast(`${store.name} saved.`);
          m.close();
          load();
        } catch (err) { toast((err as Error).message, 'bad'); }
      });
    }

    load();
  },
};
