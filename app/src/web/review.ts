import { sb, q, rpc, signedUrls, wibDateTime, wibTime, dayLabel, type Row } from '../supa';
import { esc, pill, toast, fail, empty, ask, modal } from '../ui';
import { storeSelect, setParams, badgesChanged, type Page } from './pages';

const FACE_LABEL: Record<string, string> = { match: 'match ✓', no_match: 'no match ✗', no_face: 'no face ✗', skipped: 'not checked', pending: 'not checked' };
const SPOOF_LABEL: Record<string, string> = { real: 'real ✓', spoof: 'spoof ✗', skipped: 'not checked', pending: 'not checked' };

// ── Store Attendance Review ─────────────────────────────────────────────
export const reviewPage: Page = {
  key: 'review', title: 'Attendance Review', icon: 'flag', section: 'Shift & Attendance',
  render(el, ctx, params) {
    let store = params.get('store') || '';
    el.innerHTML = `<div class="toolbar">${storeSelect(ctx, store, { all: true })}<span class="grow"></span></div><div data-list></div>`;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    el.querySelector('select')!.addEventListener('change', (e) => { store = (e.target as HTMLSelectElement).value; setParams('review', { store }); load(); });

    async function load() {
      list.innerHTML = empty('Loading…');
      try {
        let query = sb.from('punches').select('*, employees(full_name, position, profile_photo_path), stores(name, is_test)')
          .or('review_status.eq.flagged,late_out_status.eq.pending').order('at', { ascending: false }).limit(200);
        if (store) query = query.eq('store_id', store);
        const rows = await q<Row[]>(query);
        const [urls, faces] = await Promise.all([
          signedUrls('selfies', rows.map((r) => r.selfie_path)),
          signedUrls('profiles', rows.map((r) => r.employees?.profile_photo_path)),
        ]);
        list.innerHTML = rows.length ? `<div class="review-grid">${rows.map((r) => {
          const why = [
            r.gps_flag && r.review_status === 'flagged' && `Outside the location${r.distance_m ? ` (${Math.round(r.distance_m)} m away)` : ' (no GPS)'}`,
            r.photo_flag && r.review_status === 'flagged' && 'No selfie',
            r.spoof === 'spoof' && 'Anti-spoof failed: looks like a photo or a screen',
            r.liveness === 'fail' && 'Liveness failed: head turn not done',
            r.face_result === 'no_match' && `Face does not match the profile photo${r.face_score != null ? ` (distance ${Number(r.face_score).toFixed(2)})` : ''}`,
            r.face_result === 'no_face' && 'No face found in the selfie',
            r.selfie_path && r.review_status === 'flagged' && r.liveness === 'skipped' && 'Liveness not checked (phone camera used or checks unavailable)',
            r.late_out_status === 'pending' && 'Clock-out after the shift end',
          ].filter(Boolean);
          return `<div class="card rv">
            <div class="rv-photos"><div class="rv-photo">${urls[r.selfie_path] ? `<img src="${urls[r.selfie_path]}" alt="Selfie of ${esc(r.employees?.full_name)}" loading="lazy">` : '<span>No photo</span>'}</div>
              ${faces[r.employees?.profile_photo_path] ? `<div class="rv-photo ref"><img src="${faces[r.employees.profile_photo_path]}" alt="Profile photo of ${esc(r.employees?.full_name)}" loading="lazy"><span class="rv-tag">Profile</span></div>` : ''}</div>
            <div class="rv-body"><b>${esc(r.employees?.full_name)}</b> <span class="muted tiny">${esc(r.employees?.position)}</span>
              <div class="small">${r.kind === 'in' ? 'Clock in' : 'Clock out'} · ${wibDateTime(r.at)} · ${esc(r.stores?.name ?? r.place)}</div>
              <div class="small muted">At: ${esc(r.place)}${r.lat != null ? ` · <a class="link" target="_blank" rel="noopener" href="https://www.openstreetmap.org/?mlat=${r.lat}&mlon=${r.lng}#map=18/${r.lat}/${r.lng}">map</a> · ±${Math.round(r.accuracy_m ?? 0)} m` : ''}</div>
              <div class="small">Face: ${esc(FACE_LABEL[r.face_result] ?? r.face_result)} · Live ${r.liveness === 'pass' ? '✓' : r.liveness === 'fail' ? '✗' : '–'} · Spoof: ${esc(SPOOF_LABEL[r.spoof] ?? r.spoof)}</div>
              <ul class="why">${why.map((w) => `<li>${esc(w as string)}</li>`).join('')}</ul>
              <div class="actions left">
                ${r.review_status === 'flagged' ? `<button class="btn sm" data-act="reviewed" data-id="${r.id}">Mark reviewed</button>` : ''}
                ${r.late_out_status === 'pending' ? `<button class="btn sm primary" data-act="approve_late" data-id="${r.id}">Approve late out</button><button class="btn sm" data-act="reject_late" data-id="${r.id}">Reject</button>` : ''}
              </div></div></div>`;
        }).join('')}</div>` : empty('Nothing to review. 🎉');
        list.querySelectorAll<HTMLButtonElement>('[data-act]').forEach((b) => b.addEventListener('click', async () => {
          b.disabled = true;
          try {
            await rpc('review_punch', { p_punch: b.dataset.id, p_action: b.dataset.act });
            toast(b.dataset.act === 'reviewed' ? 'Marked reviewed.' : b.dataset.act === 'approve_late' ? 'Late clock-out approved: hours count to the clock-out.' : 'Late clock-out rejected: hours count to the rostered end.');
            badgesChanged();
            load();
          } catch (e) { toast((e as Error).message, 'bad'); b.disabled = false; }
        }));
      } catch (e) { fail(list, e); }
    }
    load();
  },
};

// ── Attendance Corrections ──────────────────────────────────────────────
export const correctionsPage: Page = {
  key: 'corrections', title: 'Corrections', icon: 'edit', section: 'Shift & Attendance',
  render(el, ctx, params) {
    let status = params.get('status') || 'waiting';
    let store = params.get('store') || '';
    el.innerHTML = `<div class="toolbar">${storeSelect(ctx, store, { all: true })}
      <div class="seg">${['waiting', 'approved', 'rejected', 'withdrawn'].map((s) => `<button class="btn sm ${s === status ? 'on' : ''}" data-s="${s}">${s[0].toUpperCase() + s.slice(1)}</button>`).join('')}</div></div>
      <div class="card flush"><div class="tbl-wrap" data-list></div></div>`;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    el.querySelector('select')!.addEventListener('change', (e) => { store = (e.target as HTMLSelectElement).value; load(); });
    el.querySelectorAll<HTMLButtonElement>('[data-s]').forEach((b) => b.addEventListener('click', () => {
      status = b.dataset.s!;
      el.querySelectorAll('[data-s]').forEach((x) => x.classList.toggle('on', x === b));
      load();
    }));

    async function load() {
      setParams('corrections', { status, store });
      list.innerHTML = empty('Loading…');
      try {
        let rows = await q<Row[]>(sb.from('attendance_corrections').select('*, employees(full_name, position, home_store_id)')
          .eq('status', status).order('created_at', { ascending: false }).limit(200));
        if (store) rows = rows.filter((r) => r.employees?.home_store_id === store);
        const dates = rows.map((r) => r.work_date).sort();
        const orig = dates.length ? await rpc<Row[]>('attendance_days', { p_from: dates[0], p_to: dates[dates.length - 1], p_include_test: true }) : [];
        const urls = await signedUrls('evidence', rows.flatMap((r) => r.photo_paths));
        list.innerHTML = rows.length ? `<table class="tbl"><thead><tr><th>Person</th><th>Day</th><th>Shift</th><th>Original</th><th>Requested</th><th>Reason</th><th>Evidence</th><th></th></tr></thead><tbody>
          ${rows.map((r) => {
            const o = orig.find((x) => x.employee_id === r.employee_id && x.work_date === r.work_date);
            const store = ctx.stores.find((s) => s.id === r.employees?.home_store_id)?.name ?? '';
            return `<tr><td><b>${esc(r.employees?.full_name)}</b><div class="tiny muted">${esc(r.employees?.position)} · ${esc(store)}</div></td>
              <td class="nowrap">${esc(dayLabel(r.work_date))}</td>
              <td class="nowrap muted">${esc(o?.shift_label ?? '—')}</td>
              <td class="nowrap">${o?.in_at && !o.corrected ? wibTime(o.in_at) : '—'} → ${o?.out_at && !o.corrected ? wibTime(o.out_at) : '—'}</td>
              <td class="nowrap"><b>${r.req_in?.slice(0, 5) ?? '—'} → ${r.req_out?.slice(0, 5) ?? '—'}</b></td>
              <td>${esc(r.reason)}${r.decision_note ? `<div class="tiny muted">Note: ${esc(r.decision_note)}</div>` : ''}</td>
              <td><div class="thumbs">${r.photo_paths.map((p: string) => urls[p] ? `<button class="thumb" data-img="${esc(urls[p])}"><img src="${esc(urls[p])}" alt="Evidence photo" loading="lazy"></button>` : '').join('')}</div></td>
              <td class="nowrap">${r.status === 'waiting' ? `<button class="btn sm primary" data-ok="${r.id}">Approve</button> <button class="btn sm" data-no="${r.id}">Reject</button>` : pill(r.status)}</td></tr>`;
          }).join('')}</tbody></table>` : empty(`No ${status} corrections.`);
        list.querySelectorAll<HTMLButtonElement>('[data-img]').forEach((b) => b.addEventListener('click', () => modal('Evidence', `<img class="full" src="${b.dataset.img}" alt="Evidence photo">`, { wide: true })));
        list.querySelectorAll<HTMLButtonElement>('[data-ok]').forEach((b) => b.addEventListener('click', () => decide(b.dataset.ok!, true)));
        list.querySelectorAll<HTMLButtonElement>('[data-no]').forEach((b) => b.addEventListener('click', () => decide(b.dataset.no!, false)));
      } catch (e) { fail(list, e); }
    }

    async function decide(id: string, ok: boolean) {
      let note: string | null = '';
      if (!ok) {
        note = await ask('Reject correction', 'Note for the barista (required)', { required: true, ok: 'Reject' });
        if (note === null) return;
      }
      try {
        await rpc('decide_correction', { p_id: id, p_approve: ok, p_note: note });
        toast(ok ? 'Approved. Attendance recalculated.' : 'Rejected. The barista will see your note.');
        badgesChanged();
        load();
      } catch (e) { toast((e as Error).message, 'bad'); }
    }
    load();
  },
};
