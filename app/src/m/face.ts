// Face checks on the clock-in selfie (spec 5.6), run on the phone with open models that ship
// with the app (public/models). Nothing is sent to an outside service.
//   Face match:  the selfie's face vs the profile photo (distance between face fingerprints).
//   Liveness:    a random left/right head-turn challenge.
//   Anti-spoof:  a printed photo or a screen stays flat when it moves, so its head-turn
//                measure barely changes. A face that never turns in 3D counts as a spoof.
// The server decides what each result means (off / shadow / enforce) and can refuse the punch.
import type * as FA from '@vladmandic/face-api';
import { sb, signedUrls, type Row } from '../supa';
import { esc, icon } from '../ui';
import { shrink } from './camera';

export interface FaceSettings {
  match: { mode: string; max_distance: number };
  liveness: { mode: string; min_turn: number; seconds: number };
  spoof: { mode: string; min_motion: number };
}
export const FACE_DEFAULTS: FaceSettings = {
  match: { mode: 'shadow', max_distance: 0.5 },
  liveness: { mode: 'shadow', min_turn: 0.18, seconds: 8 },
  spoof: { mode: 'enforce', min_motion: 0.05 },
};
export interface FaceResult {
  face_result: 'match' | 'no_match' | 'no_face' | 'skipped';
  face_distance: number | null;
  liveness: 'pass' | 'fail' | 'skipped';
  spoof: 'real' | 'spoof' | 'skipped';
  detail: Row;
}

export async function loadFaceSettings(): Promise<FaceSettings> {
  try {
    const { data } = await sb.from('app_settings').select('value').eq('key', 'face_checks').maybeSingle();
    const v = (data?.value ?? {}) as Partial<FaceSettings>;
    return { match: { ...FACE_DEFAULTS.match, ...v.match }, liveness: { ...FACE_DEFAULTS.liveness, ...v.liveness }, spoof: { ...FACE_DEFAULTS.spoof, ...v.spoof } };
  } catch { return FACE_DEFAULTS; }
}

// ── Models ───────────────────────────────────────────────────────────────
let loading: Promise<typeof FA> | null = null;
/** Load the face models once (about 7 MB, kept in the phone's cache after the first time). */
export function loadFace(): Promise<typeof FA> {
  loading ??= (async () => {
    const fa = await import('@vladmandic/face-api');
    // The bundled TensorFlow picks WebGL when the phone has it, else the CPU.
    const tf = fa.tf as unknown as { setBackend(b: string): Promise<boolean>; ready(): Promise<void> };
    if (!(await tf.setBackend('webgl').catch(() => false))) await tf.setBackend('cpu');
    await tf.ready();
    const url = new URL('models/', document.baseURI).href;
    await Promise.all([fa.nets.tinyFaceDetector.loadFromUri(url), fa.nets.faceLandmark68TinyNet.loadFromUri(url), fa.nets.faceRecognitionNet.loadFromUri(url)]);
    return fa;
  })();
  loading.catch(() => { loading = null; });
  return loading;
}
const opts = (fa: typeof FA, size = 320) => new fa.TinyFaceDetectorOptions({ inputSize: size, scoreThreshold: 0.5 });

/**
 * Head turn from the 68 landmarks: where the nose tip sits between the two jaw edges.
 * 0 = straight. In camera coordinates (not mirrored) a turn to the person's own left moves the
 * nose toward the image's right, so the value goes positive; a turn to their right goes negative.
 * A flat photo keeps the same value however it is tilted, which is what the anti-spoof uses.
 */
export function yawOf(lm: FA.FaceLandmarks68): number {
  const p = lm.positions, l = p[0], r = p[16], nose = p[30];
  const w = r.x - l.x;
  return w ? (nose.x - (l.x + r.x) / 2) / w : 0;
}

type Img = HTMLImageElement | HTMLCanvasElement | HTMLVideoElement;
/** Face fingerprint of the largest face in a picture, or null when there is no face. */
export async function descriptorOf(input: Img): Promise<Float32Array | null> {
  const fa = await loadFace();
  const r = await fa.detectSingleFace(input, opts(fa, 416)).withFaceLandmarks(true).withFaceDescriptor();
  return r?.descriptor ?? null;
}
/** How many faces a picture has (for the profile photo check). */
export async function countFaces(input: Img): Promise<number> {
  const fa = await loadFace();
  return (await fa.detectAllFaces(input, opts(fa, 416))).length;
}
const blobImage = (b: Blob) => new Promise<HTMLImageElement>((res, rej) => {
  const img = new Image();
  img.onload = () => res(img); img.onerror = rej;
  img.src = URL.createObjectURL(b);
});
const urlImage = (u: string) => new Promise<HTMLImageElement>((res, rej) => {
  const img = new Image();
  img.crossOrigin = 'anonymous';
  img.onload = () => res(img); img.onerror = rej;
  img.src = u;
});

/** Reference fingerprint from the person's profile photo (null if there is none or no face in it). */
export async function referenceDescriptor(profilePath: string | null | undefined): Promise<Float32Array | null> {
  if (!profilePath) return null;
  try {
    const url = (await signedUrls('profiles', [profilePath]))[profilePath];
    return url ? await descriptorOf(await urlImage(url)) : null;
  } catch { return null; }
}

/** Does this photo have exactly one face? Used when taking a profile photo. */
export async function checkProfilePhoto(b: Blob): Promise<string | null> {
  try {
    const n = await countFaces(await blobImage(b));
    return n === 0 ? 'No face found. Take it again: good light, face the camera.' : n > 1 ? 'More than one face. Take it again with only you in the photo.' : null;
  } catch { return null; } // the check could not run: don't block
}

const distance = (a: Float32Array, b: Float32Array) => Math.sqrt(a.reduce((s, v, i) => s + (v - b[i]) ** 2, 0));
/** The turned face must still be the person from the straight photo (looser: the angle changes the fingerprint). */
const SAME_PERSON_TURNED = 0.7;
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const round = (n: number, d = 3) => Math.round(n * 10 ** d) / 10 ** d;

/**
 * Live selfie with the face checks. Resolves with the photo and the results,
 * or null when cancelled. Falls back to the phone camera (checks skipped) when needed.
 */
export function faceSelfie(host: HTMLElement, s: FaceSettings, reference: Promise<Float32Array | null>): Promise<{ blob: Blob; face: FaceResult } | null> {
  return new Promise((resolve) => {
    host.innerHTML = `<div class="cam"><div class="cam-view"><video playsinline muted autoplay></video><div class="cam-oval"></div>
        <div class="cam-arrow" hidden></div><p class="cam-hint">Getting the face check ready…</p></div>
      <div class="cam-actions"><div class="cam-steps"><span data-s="1">Look straight</span><span data-s="2">Turn your head</span><span data-s="3">Done</span></div>
      <label class="btn link-btn">Use phone camera instead<input type="file" accept="image/*" capture="user" hidden></label></div></div>`;
    const video = host.querySelector('video')!;
    const hint = host.querySelector<HTMLElement>('.cam-hint')!, arrow = host.querySelector<HTMLElement>('.cam-arrow')!;
    const file = host.querySelector<HTMLInputElement>('input[type=file]')!;
    let stream: MediaStream | null = null, done = false;
    const stop = () => { done = true; stream?.getTracks().forEach((t) => t.stop()); };
    const say = (t: string) => { hint.textContent = t; };
    const step = (n: number) => host.querySelectorAll<HTMLElement>('[data-s]').forEach((x) => { x.className = Number(x.dataset.s) < n ? 'ok' : Number(x.dataset.s) === n ? 'now' : ''; });
    const liveOff = s.liveness.mode === 'off' && s.spoof.mode === 'off';

    /** The file picker path: match only, liveness and anti-spoof can't run on a still photo. */
    file.addEventListener('change', async () => {
      const f = file.files?.[0];
      stop();
      if (!f) return resolve(null);
      const blob = await shrink(f, 720, 0.82);
      resolve({ blob, face: await matchOnly(blob, s, reference, 'phone camera') });
    });

    const grab = () => {
      const w = video.videoWidth, h = video.videoHeight, k = Math.min(1, 720 / Math.max(w, h));
      const c = document.createElement('canvas');
      c.width = Math.round(w * k); c.height = Math.round(h * k);
      const g = c.getContext('2d')!;
      g.translate(c.width, 0); g.scale(-1, 1); // mirrored like the preview and the profile photo
      g.drawImage(video, 0, 0, c.width, c.height);
      return c;
    };

    (async () => {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user', width: { ideal: 720 }, height: { ideal: 960 } }, audio: false });
        video.srcObject = stream;
        await new Promise((r) => (video.readyState >= 2 ? r(null) : video.addEventListener('loadeddata', () => r(null), { once: true })));
      } catch {
        host.querySelector('.cam-view')!.innerHTML = `<p class="cam-hint static">Live camera isn’t available here. Use your phone camera below. The punch will be reviewed.</p>`;
        return;
      }
      let fa: typeof FA;
      try { fa = await Promise.race([loadFace(), sleep(25000).then(() => { throw new Error('slow'); })]); }
      catch {
        // Models didn't load (very slow connection): take a plain selfie, checks skipped, punch reviewed.
        say('Face check unavailable. Look at the camera…');
        await sleep(1500);
        if (done) return;
        const c = grab(); stop();
        c.toBlob((b) => resolve(b ? { blob: b, face: { face_result: 'skipped', face_distance: null, liveness: 'skipped', spoof: 'skipped', detail: { why: 'models did not load' } } } : null), 'image/jpeg', 0.82);
        return;
      }
      const detect = async () => {
        const r = await fa.detectSingleFace(video, opts(fa)).withFaceLandmarks(true);
        return r ? { yaw: yawOf(r.landmarks), box: r.detection.box } : null;
      };

      // 1 · Look straight: a steady, frontal face for a moment, then take the photo.
      step(1); say('Look straight at the camera, face inside the oval.');
      let steady: number[] = [], shot: HTMLCanvasElement | null = null;
      const t0 = Date.now();
      while (!done && !shot) {
        const d = await detect();
        // Faces and phone angles differ: the "straight" tolerance widens a little with time.
        const limit = 0.08 + Math.min(0.08, Math.floor((Date.now() - t0) / 4000) * 0.04);
        if (!d) { steady = []; say(Date.now() - t0 > 8000 ? 'No face found. Move into good light, face inside the oval.' : 'Look straight at the camera, face inside the oval.'); }
        else if (d.box.width < video.videoWidth * 0.18) { steady = []; say('Come a little closer.'); }
        else if (Math.abs(d.yaw) > limit) { steady = []; say('Look straight at the camera.'); }
        else if (steady.push(d.yaw) >= 3) shot = grab();
        await sleep(80);
      }
      // The turn is measured from this resting position, not from an ideal zero.
      const base = steady.length ? steady.reduce((x, y) => x + y, 0) / steady.length : 0;
      if (done || !shot) return;
      const blob: Blob = await new Promise((r) => shot!.toBlob((b) => r(b!), 'image/jpeg', 0.82));
      const mine = descriptorOf(shot); // runs while the challenge goes on

      // 2 · Head turn: random direction, up to two tries.
      let liveness: FaceResult['liveness'] = 'skipped', spoof: FaceResult['spoof'] = 'skipped';
      const tries: Row[] = [];
      let turned: HTMLCanvasElement | null = null;
      if (!liveOff) {
        step(2);
        for (let attempt = 1; attempt <= 2 && !done; attempt++) {
          const dir: 'left' | 'right' = Math.random() < 0.5 ? 'left' : 'right';
          arrow.hidden = false; arrow.className = `cam-arrow ${dir}`; arrow.innerHTML = icon(dir === 'left' ? 'left' : 'right');
          say(`${attempt === 2 ? 'Once more: ' : ''}slowly turn your head to the ${dir.toUpperCase()}.`);
          const yaws: number[] = [];
          let seen = 0, frames = 0, reached = false;
          const end = Date.now() + s.liveness.seconds * 1000;
          while (!done && Date.now() < end) {
            const d = await detect();
            frames++;
            if (d) {
              seen++; yaws.push(d.yaw);
              // The person's left = positive in camera coordinates (see yawOf).
              const turn = d.yaw - base;
              if ((dir === 'left' && turn > s.liveness.min_turn) || (dir === 'right' && turn < -s.liveness.min_turn)) { reached = true; turned = grab(); break; }
            }
            await sleep(60);
          }
          const range = yaws.length ? Math.max(...yaws) - Math.min(...yaws) : 0;
          const flat = seen >= Math.max(5, frames * 0.6) && range < s.spoof.min_motion;
          tries.push({ dir, reached, base: round(base), range: round(range), seen, frames });
          if (reached) { liveness = 'pass'; spoof = 'real'; break; }
          liveness = 'fail';
          spoof = flat ? 'spoof' : seen >= 5 ? 'real' : 'skipped';
          arrow.hidden = true;
          if (attempt === 1) { say(flat ? 'We need to see a real head turn.' : 'We didn’t see the turn.'); await sleep(1400); }
        }
      }
      arrow.hidden = true;
      step(3); say('Checking…');
      const [a, ref, t] = await Promise.all([mine, reference, turned ? descriptorOf(turned) : Promise.resolve(null)]);
      stop();
      let turnDistance: number | null = null;
      if (liveness === 'pass' && a) {
        // Someone else's face in the turn (e.g. a held-up photo for the straight shot): not live.
        turnDistance = t ? round(distance(a, t)) : null;
        if (turnDistance == null || turnDistance > SAME_PERSON_TURNED) liveness = 'fail';
      }
      const dist = a && ref ? distance(a, ref) : null;
      resolve({ blob, face: {
        face_result: !a ? 'no_face' : !ref || s.match.mode === 'off' ? 'skipped' : dist! <= s.match.max_distance ? 'match' : 'no_match',
        face_distance: dist == null ? null : round(dist),
        liveness: s.liveness.mode === 'off' && liveness !== 'pass' ? 'skipped' : liveness,
        spoof: s.spoof.mode === 'off' ? 'skipped' : spoof,
        detail: { tries, turn_distance: turnDistance, reference: ref ? 'profile photo' : 'no profile photo', threshold: s.match.max_distance, min_turn: s.liveness.min_turn },
      } });
    })().catch((e) => { stop(); say(String((e as Error).message ?? e)); });
  });
}

async function matchOnly(blob: Blob, s: FaceSettings, reference: Promise<Float32Array | null>, via: string): Promise<FaceResult> {
  try {
    const [a, ref] = await Promise.all([descriptorOf(await blobImage(blob)), reference]);
    const dist = a && ref ? distance(a, ref) : null;
    return { face_result: !a ? 'no_face' : !ref || s.match.mode === 'off' ? 'skipped' : dist! <= s.match.max_distance ? 'match' : 'no_match',
      face_distance: dist == null ? null : round(dist), liveness: 'skipped', spoof: 'skipped', detail: { via, reference: ref ? 'profile photo' : 'no profile photo' } };
  } catch {
    return { face_result: 'skipped', face_distance: null, liveness: 'skipped', spoof: 'skipped', detail: { via, why: 'check could not run' } };
  }
}

export const faceSummary = (r: Row) => `${esc(r.face_result)}${r.face_score != null ? ` (${Number(r.face_score).toFixed(2)})` : ''}`;
