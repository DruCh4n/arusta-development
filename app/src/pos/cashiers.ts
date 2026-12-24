import { sb, q, rpc, type Row, wibTime } from '../supa';
import { esc, icon, fail, toast, modal, empty, busy } from '../ui';
import { storeSelect, setParams, type Page } from '../web/pages';
import { CASHIER_COLS } from './common';

export const posCashiersPage: Page = {
  key: 'pos-cashiers', title: 'Cashiers', icon: 'users', section: 'People', area: 'pos',
  render(el, ctx, params) {
    const admin = ['admin', 'ops_head'].includes(ctx.me.people_role);
    el.innerHTML = `<div class="toolbar">${storeSelect(ctx, params.get('store') ?? '', { all: true })}<span class="grow"></span></div>
      <div class="card flush"><div class="tbl-wrap" data-list>${empty('Loading…')}</div></div>
      <p class="muted small">People come from Employees in HR. A cashier picks their name on the shop tablet and types their PIN.</p>`;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    const sel = el.querySelector<HTMLSelectElement>('select')!;
    let emps: Row[] = [];
    let cash: Row[] = [];

    async function load() {
      setParams('pos-cashiers', { store: sel.value });
      try {
        const ids = sel.value ? [sel.value] : ctx.scopeStores.map((s) => s.id);
        [emps, cash] = await Promise.all([
          q<Row[]>(sb.from('employees').select('id, full_name, position, home_store_id').eq('active', true).eq('kind', 'barista').in('home_store_id', ids).order('full_name')),
          q<Row[]>(sb.from('pos_cashiers').select(CASHIER_COLS)),
        ]);
        const storeName = (id: string) => ctx.stores.find((s) => s.id === id)?.name ?? '—';
        if (!emps.length) { list.innerHTML = empty('No store staff here yet. Add people on Employees in HR.'); return; }
        list.innerHTML = `<table class="tbl"><thead><tr><th>Name</th><th>Shop</th><th>Position</th><th>Can sell</th><th>Discount up to</th><th>Supervisor</th><th>PIN</th><th></th></tr></thead><tbody>
          ${emps.map((e) => {
            const c = cash.find((x) => x.employee_id === e.id);
            const locked = c?.locked_until && new Date(c.locked_until) > new Date();
            return `<tr><td><b>${esc(e.full_name)}</b></td><td>${esc(storeName(e.home_store_id))}</td><td>${esc(e.position)}</td>
              <td>${!c ? '<span class="pill muted">Not set up</span>' : c.can_sell ? '<span class="pill ok">Yes</span>' : '<span class="pill muted">No</span>'}</td>
              <td>${c ? `${Number(c.max_discount_pct)}%` : '—'}</td>
              <td>${c?.is_supervisor ? '<span class="pill info">Supervisor</span>' : ''}</td>
              <td>${locked ? `<span class="pill bad">Locked until ${wibTime(c!.locked_until)}</span>` : c?.pin_set_at ? '<span class="pill ok">Set</span>' : '<span class="pill warn">No PIN</span>'}</td>
              <td class="r nowrap"><button class="btn sm" data-edit="${e.id}">${icon('edit')}Edit</button>
                <button class="btn sm" data-pin="${e.id}">${icon('key')}${c?.pin_set_at ? 'New PIN' : 'Set PIN'}</button>
                ${locked ? `<button class="btn sm" data-unlock="${e.id}">${icon('unlock')}Unlock</button>` : ''}</td></tr>`;
          }).join('')}</tbody></table>`;
        list.querySelectorAll<HTMLButtonElement>('[data-edit]').forEach((b) => b.addEventListener('click', () => edit(b.dataset.edit!)));
        list.querySelectorAll<HTMLButtonElement>('[data-pin]').forEach((b) => b.addEventListener('click', () => setPin(b.dataset.pin!)));
        list.querySelectorAll<HTMLButtonElement>('[data-unlock]').forEach((b) => b.addEventListener('click', async () => {
          try { await rpc('pos_unlock_cashier', { p_employee: b.dataset.unlock }); toast('Unlocked.'); load(); } catch (err) { toast((err as Error).message, 'bad'); }
        }));
      } catch (e) { fail(list, e); }
    }

    function edit(id: string) {
      const e = emps.find((x) => x.id === id)!;
      const c = cash.find((x) => x.employee_id === id);
      const canSup = admin;
      const m = modal(`Cashier: ${e.full_name}`, `<form class="form">
        <label class="chk"><input type="checkbox" name="can_sell" ${c ? (c.can_sell ? 'checked' : '') : 'checked'}> Can sell on the till</label>
        <label>Highest discount they can give alone (%)<input name="max" type="number" min="0" max="100" step="0.5" value="${c ? Number(c.max_discount_pct) : 10}"></label>
        <label class="chk"><input type="checkbox" name="sup" ${c?.is_supervisor ? 'checked' : ''} ${canSup ? '' : 'disabled'}> Supervisor: approves bigger discounts, cancelled sales and returns with their PIN</label>
        ${canSup ? '' : '<p class="muted small">Only an Admin or Ops Head can make someone a supervisor.</p>'}
        <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Save</button></div></form>`);
      m.el.querySelector('form')!.addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const f = new FormData(ev.target as HTMLFormElement);
        try {
          await rpc('pos_save_cashier', { p_employee: id, p_can_sell: !!f.get('can_sell'), p_is_supervisor: canSup ? !!f.get('sup') : !!c?.is_supervisor, p_max_discount: Number(f.get('max') || 0) });
          toast('Saved.');
          m.close();
          load();
        } catch (err) { toast((err as Error).message, 'bad'); }
      });
    }

    function setPin(id: string) {
      const e = emps.find((x) => x.id === id)!;
      const m = modal(`PIN for ${e.full_name}`, `<form class="form">
        <label>New 6-digit PIN<input name="pin" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" autocomplete="off" required class="pin-in"></label>
        <label>Type it again<input name="pin2" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" autocomplete="off" required class="pin-in"></label>
        <p class="muted small">Tell the person their PIN face to face. Nobody can read it back later, not even an Admin; if it's forgotten, set a new one here.</p>
        <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Save PIN</button></div></form>`);
      m.el.querySelector('form')!.addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const f = new FormData(ev.target as HTMLFormElement);
        if (f.get('pin') !== f.get('pin2')) return toast('The two PINs are different.', 'bad');
        const btn = m.el.querySelector<HTMLButtonElement>('button.primary');
        busy(btn, true, 'Saving…');
        try {
          await rpc('pos_set_pin', { p_employee: id, p_pin: String(f.get('pin')) });
          toast('PIN saved.');
          m.close();
          load();
        } catch (err) { toast((err as Error).message, 'bad'); busy(btn, false); }
      });
    }

    sel.addEventListener('change', load);
    load();
  },
};
