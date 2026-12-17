import { createClient } from '@supabase/supabase-js';

// Public values: the publishable key only allows what the database privacy rules allow.
export const SUPABASE_URL = 'https://sprjjmldbqdjzpidqaef.supabase.co';
export const SUPABASE_KEY = 'sb_publishable_LRvkAZnRhEYkEc28vGWIRQ_ccmcCDkE';

export const sb = createClient(SUPABASE_URL, SUPABASE_KEY, {
  auth: { persistSession: true, storageKey: 'arusta.auth', autoRefreshToken: true },
});

/* eslint-disable @typescript-eslint/no-explicit-any */
export type Row = Record<string, any>;

/** Call a database function; throws with the readable message the rules raise. */
export async function rpc<T = Row[]>(fn: string, args: Row = {}): Promise<T> {
  const { data, error } = await sb.rpc(fn, args);
  if (error) throw new Error(cleanError(error.message));
  return data as T;
}

/** Await a query builder; throws on error. */
export async function q<T = Row[]>(p: PromiseLike<{ data: unknown; error: { message: string } | null }>): Promise<T> {
  const { data, error } = await p;
  if (error) throw new Error(cleanError(error.message));
  return data as T;
}

function cleanError(m: string): string {
  if (/row-level security/i.test(m)) return 'You are not allowed to change this.';
  if (/duplicate key/i.test(m)) return 'That already exists.';
  return m;
}

export interface Me {
  user_id: string;
  email: string;
  display_name: string;
  people_role: 'admin' | 'pt' | 'ops_head' | 'am' | 'store_device' | 'staff';
  employee_id: string | null;
  employee_kind: 'barista' | 'ho' | null;
  emp_position: string | null;
  pages: string[];
  store_ids: string[];
}

export async function loadMe(): Promise<Me | null> {
  const rows = await rpc<Me[]>('whoami');
  return rows[0] ?? null;
}

/** Upload an image to a private bucket under the user's own folder. Returns the storage path. */
export async function uploadImage(bucket: 'selfies' | 'evidence' | 'profiles', userId: string, blob: Blob, ext = 'jpg'): Promise<string> {
  const path = `${userId}/${wibDate()}/${Date.now()}-${Math.random().toString(36).slice(2, 7)}.${ext}`;
  const { error } = await sb.storage.from(bucket).upload(path, blob, { contentType: blob.type || 'image/jpeg', upsert: false });
  if (error) throw new Error(error.message);
  return path;
}

export async function signedUrls(bucket: string, paths: string[]): Promise<Record<string, string>> {
  const list = [...new Set(paths.filter(Boolean))];
  if (!list.length) return {};
  const { data } = await sb.storage.from(bucket).createSignedUrls(list, 600);
  const out: Record<string, string> = {};
  for (const d of data ?? []) if (d.signedUrl && d.path) out[d.path] = d.signedUrl;
  return out;
}

// ── WIB time helpers: everything shown is Asia/Jakarta ──────────────────
const TZ = 'Asia/Jakarta';
export function wibDate(d: Date = new Date()): string {
  return new Intl.DateTimeFormat('en-CA', { timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit' }).format(d);
}
export function wibTime(ts: string | null | undefined): string {
  if (!ts) return '—';
  return new Intl.DateTimeFormat('en-GB', { timeZone: TZ, hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(ts));
}
export function wibDateTime(ts: string | null | undefined): string {
  if (!ts) return '—';
  return new Intl.DateTimeFormat('en-GB', { timeZone: TZ, day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(ts));
}
/** "Thu 17 Dec" from a YYYY-MM-DD date. */
export function dayLabel(d: string, opts: Intl.DateTimeFormatOptions = { weekday: 'short', day: 'numeric', month: 'short' }): string {
  return new Intl.DateTimeFormat('en-GB', { ...opts, timeZone: 'UTC' }).format(new Date(d + 'T00:00:00Z'));
}
export function addDays(d: string, n: number): string {
  const x = new Date(d + 'T00:00:00Z');
  x.setUTCDate(x.getUTCDate() + n);
  return x.toISOString().slice(0, 10);
}
export function weekStart(d: string): string {
  const x = new Date(d + 'T00:00:00Z');
  const dow = (x.getUTCDay() + 6) % 7; // Monday = 0
  return addDays(d, -dow);
}
export function hours(mins: number | null | undefined): string {
  if (mins == null) return '—';
  const h = Math.floor(mins / 60), m = mins % 60;
  return m ? `${h}h ${String(m).padStart(2, '0')}m` : `${h}h`;
}
