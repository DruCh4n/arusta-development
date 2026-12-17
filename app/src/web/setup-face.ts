import { sb, q, rpc, signedUrls, wibDateTime, type Row } from '../supa';
import { esc, toast, fail, empty } from '../ui';
import { loadFaceSettings, FACE_DEFAULTS, type FaceSettings } from '../m/face';
import type { Page } from './pages';

const MODES = [
  ['off', 'Off: not checked'],
  ['shadow', 'Shadow: record and flag for review'],
  ['enforce', 'Enforce: refuse the punch'],
];
const modeSelect = (name: string) => `<select name="${name}">${MODES.map(([v, l]) => `<option value="${v}">${l}</option>`).join('')}</select>`;

// ── Face checks (spec 5.6) ──────────────────────────────────────────────
export const faceChecksPage: Page = {
  key: 'face-checks', title: 'Face Checks', icon: 'shield', section: 'Setup',
  render(el, ctx) {
    const canSave = ['admin', 'pt'].includes(ctx.me.people_role);
    el.innerHTML = `<div class="grid2">
      <div class="card"><h2>Rules</h2><form class="form" data-f>
        <h4>Face match</h4>
        <p class="muted small">The clock-in selfie is compared with the employee's profile photo.</p>
        <div class="row2"><label>Mode${modeSelect('m_mode')}</label>
        <label>Max difference (0.2–1, lower is stricter)<input type="number" name="m_dist" min="0.2" max="1" step="0.01" required></label></div>
        <h4>Liveness</h4>
        <p class="muted small">The phone asks for a random head turn, left or right.</p>
        <div class="row3"><label>Mode${modeSelect('l_mode')}</label>
        <label>Turn needed (0.03–0.5)<input type="number" name="l_turn" min="0.03" max="0.5" step="0.01" required></label>
        <label>Seconds to turn<input type="number" name="l_sec" min="3" max="30" step="1" required></label></div>
        <h4>Anti-spoof</h4>
        <p class="muted small">A printed photo or a phone screen stays flat when it moves. A face that never turns counts as a spoof.</p>
        <div class="row2"><label>Mode${modeSelect('s_mode')}</label>
        <label>Least 3D movement (0.01–0.3)<input type="number" name="s_motion" min="0.01" max="0.3" step="0.01" required></label></div>
        <div class="actions"><button type="button" class="btn" data-reset>Use defaults</button>${canSave ? '<button class="btn primary">Save rules</button>' : ''}</div>
        ${canSave ? '' : '<p class="muted small">Only Admin and People Team can change these rules.</p>'}</form></div>
      <div class="card"><h2>How it works</h2><ul class="small">
        <li>The checks run on the phone with open face models that come with the app (about 7 MB, downloaded once). No photo goes to an outside service.</li>
        <li><b>Shadow</b> records the result. A failed or skipped check puts the punch on Attendance Review.</li>
        <li><b>Enforce</b> refuses the punch on a failed check, and also when the check could not run.</li>
        <li>"Use phone camera instead" takes a plain photo: only the face match runs, so liveness and anti-spoof count as not checked.</li>
        <li>Without a profile photo the face match counts as not checked.</li>
        <li>These checks make cheating harder but cannot stop a determined person with a modified phone. Review flagged punches.</li></ul></div></div>
      <div class="card flush"><h2 class="pad">Refused attempts (last 50)</h2><div class="tbl-wrap" data-list></div></div>`;
    const f = el.querySelector<HTMLFormElement>('[data-f]')!;
    const list = el.querySelector<HTMLElement>('[data-list]')!;
    const set = (n: string, v: string | number) => { (f.elements.namedItem(n) as HTMLInputElement).value = String(v); };
    const fill = (s: FaceSettings) => {
      set('m_mode', s.match.mode); set('m_dist', s.match.max_distance);
      set('l_mode', s.liveness.mode); set('l_turn', s.liveness.min_turn); set('l_sec', s.liveness.seconds);
      set('s_mode', s.spoof.mode); set('s_motion', s.spoof.min_motion);
    };
    if (!canSave) f.querySelectorAll('input, select').forEach((x) => ((x as HTMLInputElement).disabled = true));
    f.querySelector('[data-reset]')!.addEventListener('click', () => { fill(FACE_DEFAULTS); if (canSave) toast('Defaults filled in. Save to use them.'); });
    f.addEventListener('submit', async (e) => {
      e.preventDefault();
      const fd = new FormData(f), n = (k: string) => Number(fd.get(k));
      const value: FaceSettings = {
        match: { mode: String(fd.get('m_mode')), max_distance: n('m_dist') },
        liveness: { mode: String(fd.get('l_mode')), min_turn: n('l_turn'), seconds: n('l_sec') },
        spoof: { mode: String(fd.get('s_mode')), min_motion: n('s_motion') },
      };
      try { await rpc('save_setting', { p_key: 'face_checks', p_value: value }); toast('Face check rules saved.'); }
      catch (err) { toast((err as Error).message, 'bad'); }
    });

    async function load() {
      fill(await loadFaceSettings());
      try {
        const rows = await q<Row[]>(sb.from('face_checks').select('*, employees(full_name, position)').eq('allowed', false).order('created_at', { ascending: false }).limit(50));
        const urls = await signedUrls('selfies', rows.map((r) => r.selfie_path));
        list.innerHTML = rows.length ? `<table class="tbl"><thead><tr><th>When</th><th>Who</th><th>Selfie</th><th>Why refused</th><th>Results</th></tr></thead><tbody>${rows.map((r) => `<tr>
          <td class="nowrap">${wibDateTime(r.created_at)}</td>
          <td><b>${esc(r.employees?.full_name ?? 'Unknown')}</b><div class="tiny muted">${esc(r.employees?.position ?? '')}</div></td>
          <td>${urls[r.selfie_path] ? `<a class="thumb" href="${urls[r.selfie_path]}" target="_blank" rel="noopener"><img src="${urls[r.selfie_path]}" alt="Refused selfie" loading="lazy"></a>` : '–'}</td>
          <td class="small">${esc(r.refused_reason ?? '')}</td>
          <td class="small">Face ${esc(r.face_result)}${r.face_distance != null ? ` (${Number(r.face_distance).toFixed(2)})` : ''} · Live ${esc(r.liveness)} · Spoof ${esc(r.spoof)}</td></tr>`).join('')}</tbody></table>`
          : empty('No refused attempts.');
      } catch (e) { fail(list, e); }
    }
    load();
  },
};
