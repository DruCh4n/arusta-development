import { sb, q, type Row } from '../supa';
import { esc, icon, modal, toast, fail, empty } from '../ui';
import type { Page } from './pages';

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

function locFields(l: Row | undefined) {
  return `<div class="row3"><label>Latitude<input name="lat" type="number" step="any" value="${l?.lat ?? ''}" required></label>
    <label>Longitude<input name="lng" type="number" step="any" value="${l?.lng ?? ''}" required></label>
    <label>Radius (m)<input name="radius" type="number" min="10" max="5000" value="${l?.radius_m ?? 100}" required></label></div>
    <div class="actions left"><button type="button" class="btn sm" data-here>${icon('pin')}Use my location</button>
    <a class="link small" data-map target="_blank" rel="noopener" ${l ? `href="https://www.openstreetmap.org/?mlat=${l.lat}&mlon=${l.lng}#map=17/${l.lat}/${l.lng}"` : 'hidden'}>Check on map</a></div>`;
}

function wireHere(form: HTMLFormElement) {
  form.querySelector('[data-here]')?.addEventListener('click', () => {
    if (!navigator.geolocation) return toast('This browser has no location.', 'bad');
    navigator.geolocation.getCurrentPosition(
      (p) => {
        (form.elements.namedItem('lat') as HTMLInputElement).value = p.coords.latitude.toFixed(6);
        (form.elements.namedItem('lng') as HTMLInputElement).value = p.coords.longitude.toFixed(6);
        toast(`Location set (±${Math.round(p.coords.accuracy)} m).`);
      },
      (e) => toast(e.message, 'bad'),
      { enableHighAccuracy: true, timeout: 15000 },
    );
  });
}

export const storesPage: Page = {
  key: 'stores', title: 'Stores & Locations', icon: 'store', section: 'Setup',
  render(el) {
    el.innerHTML = `<div class="toolbar"><span class="grow"></span><button class="btn sm primary" data-new>${icon('plus')}Add store</button><button class="btn sm" data-newloc>${icon('plus')}Add office / training room</button></div>
      <div data-list></div>`;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    let data: { stores: Row[]; locs: Row[]; hrs: Row[] } = { stores: [], locs: [], hrs: [] };

    async function load() {
      try {
        const [stores, locs, hrs] = await Promise.all([
          q<Row[]>(sb.from('stores').select('*').order('name')),
          q<Row[]>(sb.from('attendance_locations').select('*').order('name')),
          q<Row[]>(sb.from('store_hours').select('*')),
        ]);
        data = { stores, locs, hrs };
        const other = locs.filter((l) => !l.store_id);
        list.innerHTML = `<div class="store-grid">${stores.map((s) => {
          const l = locs.find((x) => x.store_id === s.id);
          const h = hrs.filter((x) => x.store_id === s.id).sort((a, b) => a.isodow - b.isodow);
          return `<button class="card store-card" data-id="${s.id}"><div class="sc-top"><b>${esc(s.name)}</b><span class="code">${esc(s.code)}</span></div>
            <div class="muted small">${esc(s.area ?? '')}${s.is_test ? ' · <span class="pill warn">Practice</span>' : ''}${!s.active ? ' · <span class="pill muted">Off</span>' : ''}</div>
            <div class="small">${l ? `${icon('pin')} ${l.lat.toFixed(4)}, ${l.lng.toFixed(4)} · ${l.radius_m} m` : '<span class="bad-t">No location set</span>'}</div>
            <div class="tiny muted">${h.length ? h.map((x) => `${DAYS[x.isodow - 1]} ${x.closed ? 'closed' : `${x.open_time.slice(0, 5)}–${x.close_time.slice(0, 5)}`}`).join(' · ') : 'No opening hours'}</div></button>`;
        }).join('')}</div>
        <h2 class="mt">Other attendance locations</h2>
        <div class="card flush">${other.length ? `<table class="tbl"><thead><tr><th>Name</th><th>Type</th><th>Point</th><th>Radius</th><th></th></tr></thead><tbody>${other.map((l) => `<tr>
          <td><b>${esc(l.name)}</b></td><td>${esc(l.kind)}</td><td>${l.lat.toFixed(5)}, ${l.lng.toFixed(5)}</td><td>${l.radius_m} m</td>
          <td class="r"><button class="btn sm" data-loc="${l.id}">Edit</button></td></tr>`).join('')}</tbody></table>` : empty('None yet.')}</div>`;
        list.querySelectorAll<HTMLElement>('[data-id]').forEach((b) => b.addEventListener('click', () => editStore(b.dataset.id!)));
        list.querySelectorAll<HTMLElement>('[data-loc]').forEach((b) => b.addEventListener('click', () => editLoc(b.dataset.loc!)));
      } catch (e) { fail(list, e); }
    }

    function editStore(id?: string) {
      const s = data.stores.find((x) => x.id === id);
      const l = data.locs.find((x) => x.store_id === id);
      const h = (d: number) => data.hrs.find((x) => x.store_id === id && x.isodow === d);
      const m = modal(s ? `Edit ${s.name}` : 'Add store', `<form class="form">
        <div class="row3"><label>Code<input name="code" value="${esc(s?.code ?? '')}" required maxlength="8"></label>
          <label>Name<input name="name" value="${esc(s?.name ?? '')}" required></label>
          <label>Area<input name="area" value="${esc(s?.area ?? '')}"></label></div>
        <div class="row3"><label class="chk"><input type="checkbox" name="is_test" ${s?.is_test ? 'checked' : ''}> Practice store (kept out of reports)</label>
          <label class="chk"><input type="checkbox" name="active" ${s?.active ?? true ? 'checked' : ''}> Active</label></div>
        <h4>Attendance location</h4>${locFields(l)}
        <h4>Opening hours</h4><table class="tbl compact hours"><tbody>${DAYS.map((d, i) => {
          const x = h(i + 1);
          return `<tr><td>${d}</td><td><input type="time" name="open${i + 1}" value="${x?.open_time?.slice(0, 5) ?? '07:00'}"></td><td><input type="time" name="close${i + 1}" value="${x?.close_time?.slice(0, 5) ?? '22:00'}"></td>
            <td><label class="chk"><input type="checkbox" name="closed${i + 1}" ${x?.closed ? 'checked' : ''}> Closed</label></td></tr>`;
        }).join('')}</tbody></table>
        <p class="muted small">The roster plans 1 hour before opening and 1 hour after closing.</p>
        <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Save</button></div></form>`, { wide: true });
      const form = m.el.querySelector('form')!;
      wireHere(form);
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const fd = new FormData(form);
        try {
          const row = { code: String(fd.get('code')).trim().toUpperCase(), name: String(fd.get('name')).trim(), area: String(fd.get('area')).trim() || null, is_test: fd.has('is_test'), active: fd.has('active') };
          const saved = s ? (await q<Row[]>(sb.from('stores').update(row).eq('id', s.id).select()))[0] : (await q<Row[]>(sb.from('stores').insert(row).select()))[0];
          const loc = { name: row.name, kind: 'store', store_id: saved.id, lat: Number(fd.get('lat')), lng: Number(fd.get('lng')), radius_m: Number(fd.get('radius')) };
          if (l) await q(sb.from('attendance_locations').update(loc).eq('id', l.id));
          else await q(sb.from('attendance_locations').insert(loc));
          await q(sb.from('store_hours').upsert([1, 2, 3, 4, 5, 6, 7].map((d) => ({
            store_id: saved.id, isodow: d, open_time: fd.get(`open${d}`) || null, close_time: fd.get(`close${d}`) || null, closed: fd.has(`closed${d}`),
          }))));
          toast('Store saved.');
          m.close();
          load();
        } catch (err) { toast((err as Error).message, 'bad'); }
      });
    }

    function editLoc(id?: string) {
      const l = data.locs.find((x) => x.id === id);
      const m = modal(l ? `Edit ${l.name}` : 'Add location', `<form class="form">
        <div class="row3"><label>Name<input name="name" value="${esc(l?.name ?? '')}" required></label>
        <label>Type<select name="kind">${['office', 'training', 'event'].map((k) => `<option ${l?.kind === k ? 'selected' : ''}>${k}</option>`).join('')}</select></label>
        <label class="chk"><input type="checkbox" name="active" ${l?.active ?? true ? 'checked' : ''}> Active</label></div>
        ${locFields(l)}
        <div class="actions"><button type="button" class="btn" data-close>Cancel</button><button class="btn primary">Save</button></div></form>`);
      const form = m.el.querySelector('form')!;
      wireHere(form);
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        const fd = new FormData(form);
        const row = { name: String(fd.get('name')).trim(), kind: String(fd.get('kind')), active: fd.has('active'), lat: Number(fd.get('lat')), lng: Number(fd.get('lng')), radius_m: Number(fd.get('radius')) };
        try {
          if (l) await q(sb.from('attendance_locations').update(row).eq('id', l.id));
          else await q(sb.from('attendance_locations').insert(row));
          toast('Location saved.');
          m.close();
          load();
        } catch (err) { toast((err as Error).message, 'bad'); }
      });
    }

    el.querySelector('[data-new]')!.addEventListener('click', () => editStore());
    el.querySelector('[data-newloc]')!.addEventListener('click', () => editLoc());
    load();
  },
};

export const templatesPage: Page = {
  key: 'templates', title: 'Shift Templates', icon: 'layers', section: 'Setup',
  render(el) {
    el.innerHTML = `<div class="card flush"><div class="tbl-wrap" data-list></div></div>
      <p class="muted small">An end time earlier than the start means the shift ends the next day. Changing a template changes every schedule cell that uses it.</p>`;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    async function load() {
      try {
        const rows = await q<Row[]>(sb.from('shift_templates').select('*').order('start_time'));
        const line = (t: Row | null) => `<tr data-id="${t?.id ?? ''}">
          <td><input name="name" value="${esc(t?.name ?? '')}" placeholder="New template" required></td>
          <td><input type="time" name="start_time" value="${t?.start_time?.slice(0, 5) ?? ''}" required></td>
          <td><input type="time" name="end_time" value="${t?.end_time?.slice(0, 5) ?? ''}" required></td>
          <td><input type="number" name="grace_minutes" min="0" max="120" value="${t?.grace_minutes ?? 10}"></td>
          <td><input type="number" name="break_minutes" min="0" max="120" step="5" value="${t?.break_minutes ?? 60}"></td>
          <td><input type="color" name="color" value="${t?.color ?? '#2dd4bf'}"></td>
          <td><input type="checkbox" name="active" ${t?.active ?? true ? 'checked' : ''} aria-label="Active"></td>
          <td class="r"><button class="btn sm ${t ? '' : 'primary'}" data-save>${t ? 'Save' : 'Add'}</button></td></tr>`;
        list.innerHTML = `<table class="tbl edit"><thead><tr><th>Name</th><th>Start</th><th>End</th><th>Late grace (min)</th><th>Each break (min)</th><th>Colour</th><th>Active</th><th></th></tr></thead>
          <tbody>${rows.map(line).join('')}${line(null)}</tbody></table>`;
        list.querySelectorAll<HTMLButtonElement>('[data-save]').forEach((b) => b.addEventListener('click', async () => {
          const tr = b.closest('tr')!;
          const v = (n: string) => tr.querySelector<HTMLInputElement>(`[name="${n}"]`)!;
          const row = { name: v('name').value.trim(), start_time: v('start_time').value, end_time: v('end_time').value, grace_minutes: Number(v('grace_minutes').value), break_minutes: Number(v('break_minutes').value), color: v('color').value, active: v('active').checked };
          if (!row.name || !row.start_time || !row.end_time) return toast('Name, start and end are needed.', 'bad');
          try {
            if (tr.dataset.id) await q(sb.from('shift_templates').update(row).eq('id', tr.dataset.id));
            else await q(sb.from('shift_templates').insert(row));
            toast('Template saved.');
            load();
          } catch (e) { toast((e as Error).message, 'bad'); }
        }));
      } catch (e) { fail(list, e); }
    }
    load();
  },
};
