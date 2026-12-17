import { esc, icon } from '../ui';

/** Shrink a photo to keep uploads small (free storage is 1 GB). */
export async function shrink(file: Blob, max = 1024, quality = 0.8): Promise<Blob> {
  const url = URL.createObjectURL(file);
  try {
    const img = await new Promise<HTMLImageElement>((res, rej) => {
      const i = new Image();
      i.onload = () => res(i);
      i.onerror = () => rej(new Error('Could not read the photo.'));
      i.src = url;
    });
    const scale = Math.min(1, max / Math.max(img.naturalWidth, img.naturalHeight));
    const c = document.createElement('canvas');
    c.width = Math.round(img.naturalWidth * scale);
    c.height = Math.round(img.naturalHeight * scale);
    c.getContext('2d')!.drawImage(img, 0, 0, c.width, c.height);
    return await new Promise<Blob>((res) => c.toBlob((b) => res(b!), 'image/jpeg', quality));
  } finally {
    URL.revokeObjectURL(url);
  }
}

/**
 * Front-camera selfie inside the page. Resolves with a JPEG, or null if cancelled.
 * Falls back to the phone's own camera picker when live video isn't available.
 */
export function selfie(host: HTMLElement, hint: string): Promise<Blob | null> {
  return new Promise((resolve) => {
    host.innerHTML = `<div class="cam"><div class="cam-view"><video playsinline muted autoplay></video><div class="cam-oval"></div><p class="cam-hint">${esc(hint)}</p></div>
      <div class="cam-actions"><button class="btn primary big" data-shot disabled>${icon('camera')}Take selfie</button>
      <label class="btn link-btn">Use phone camera instead<input type="file" accept="image/*" capture="user" hidden></label></div></div>`;
    const video = host.querySelector('video')!;
    const shot = host.querySelector<HTMLButtonElement>('[data-shot]')!;
    const file = host.querySelector<HTMLInputElement>('input[type=file]')!;
    let stream: MediaStream | null = null;
    const stop = () => stream?.getTracks().forEach((t) => t.stop());

    navigator.mediaDevices?.getUserMedia({ video: { facingMode: 'user', width: { ideal: 720 }, height: { ideal: 960 } }, audio: false })
      .then((s) => { stream = s; video.srcObject = s; shot.disabled = false; })
      .catch(() => {
        host.querySelector('.cam-view')!.innerHTML = `<p class="cam-hint static">Live camera isn’t available here. Use your phone camera below.</p>`;
      });

    shot.addEventListener('click', () => {
      const w = video.videoWidth, h = video.videoHeight;
      if (!w) return;
      const scale = Math.min(1, 720 / Math.max(w, h));
      const c = document.createElement('canvas');
      c.width = Math.round(w * scale);
      c.height = Math.round(h * scale);
      const g = c.getContext('2d')!;
      g.translate(c.width, 0);
      g.scale(-1, 1); // mirror like the preview
      g.drawImage(video, 0, 0, c.width, c.height);
      stop();
      c.toBlob((b) => resolve(b), 'image/jpeg', 0.82);
    });
    file.addEventListener('change', async () => {
      const f = file.files?.[0];
      stop();
      resolve(f ? await shrink(f, 720, 0.82) : null);
    });
  });
}

export interface Fix { lat: number | null; lng: number | null; accuracy: number | null; error?: string }

export function locate(): Promise<Fix> {
  return new Promise((resolve) => {
    if (!navigator.geolocation) return resolve({ lat: null, lng: null, accuracy: null, error: 'This phone has no location.' });
    navigator.geolocation.getCurrentPosition(
      (p) => resolve({ lat: p.coords.latitude, lng: p.coords.longitude, accuracy: p.coords.accuracy }),
      (e) => resolve({ lat: null, lng: null, accuracy: null, error: e.code === 1 ? 'Location permission was refused.' : 'Could not get your location.' }),
      { enableHighAccuracy: true, timeout: 20000, maximumAge: 0 },
    );
  });
}
