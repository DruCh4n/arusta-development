// Sales made while the internet was down wait here, on this device, until they are sent.
import { rpc, type Row } from '../supa';

export interface Queued { client_id: string; store_id: string; session: string; p: Row; created: string; total: number; cashier: string; error?: string }
const KEY = 'pragma.outbox';

export const outbox = (): Queued[] => { try { return JSON.parse(localStorage.getItem(KEY) ?? '[]'); } catch { return []; } };
function save(list: Queued[]) {
  localStorage.setItem(KEY, JSON.stringify(list));
  window.dispatchEvent(new Event('pragma-outbox'));
}
export const enqueue = (q: Queued) => save([...outbox(), q]);
export const dropQueued = (clientId: string) => save(outbox().filter((x) => x.client_id !== clientId));

/** True when an error means "no connection" rather than "the database said no". */
export const isNetErr = (e: unknown) => {
  const m = (e as Error)?.message ?? '';
  return !navigator.onLine || e instanceof TypeError || /failed to fetch|networkerror|load failed|network request failed|fetch failed/i.test(m);
};

let running = false;
/** Sends waiting sales, oldest first. Stops at the first connection problem. */
export async function syncOutbox(): Promise<{ sent: number; failed: number }> {
  let sent = 0, failed = 0;
  if (running || !navigator.onLine || !outbox().length) return { sent, failed };
  running = true;
  try {
    for (const it of outbox()) {
      try {
        const r = await rpc<Row>('pos_create_sale', { p_session: it.session, p: it.p });
        if (r?.id) { dropQueued(it.client_id); sent++; continue; }
        mark(it.client_id, r?.error ?? 'Not saved.'); failed++;
      } catch (e) {
        if (isNetErr(e)) break;
        mark(it.client_id, (e as Error).message); failed++;
      }
    }
  } finally { running = false; window.dispatchEvent(new Event('pragma-outbox')); }
  return { sent, failed };
}
function mark(clientId: string, error: string) { save(outbox().map((x) => (x.client_id === clientId ? { ...x, error } : x))); }

let started = false;
/** Keeps trying in the background: when the connection comes back and every 20 seconds. */
export function startSync() {
  if (started) return;
  started = true;
  window.addEventListener('online', () => { syncOutbox(); });
  setInterval(() => { if (outbox().length) syncOutbox(); }, 20000);
  syncOutbox();
}

/** Runs a database read; offline, or after 8 seconds on a weak connection, returns the copy saved on this device. */
export async function cachedRead<T>(key: string, fn: () => Promise<T>): Promise<{ data: T; offline: boolean }> {
  try {
    if (!navigator.onLine) throw new TypeError('Failed to fetch');
    const data = await Promise.race([fn(), new Promise<never>((_, no) => setTimeout(() => no(new TypeError('Failed to fetch (timed out)')), 8000))]);
    localStorage.setItem(key, JSON.stringify(data));
    return { data, offline: false };
  } catch (e) {
    const saved = localStorage.getItem(key);
    if (saved === null || !isNetErr(e)) throw e;
    return { data: JSON.parse(saved) as T, offline: true };
  }
}
