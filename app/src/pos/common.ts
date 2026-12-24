import { sb, q, type Row } from '../supa';
import { esc } from '../ui';
import type { Ctx } from '../web/pages';

export const SHOP_TYPES: Record<string, string> = { cafe: 'Café / coffee', optical: 'Optical shop', retail: 'Retail shop' };

/** Rupiah without decimals: Rp 25.000 */
export const rp = (n: number | string | null | undefined) =>
  n == null || n === '' ? '—' : 'Rp ' + new Intl.NumberFormat('id-ID', { maximumFractionDigits: 0 }).format(Number(n));

export interface PosStore extends Row { settings: Row | null }

/** Stores in the login's scope with their POS settings (practice stores included, marked). */
export async function posStores(ctx: Ctx): Promise<PosStore[]> {
  const rows = await q<Row[]>(sb.from('pos_store_settings').select('*'));
  return ctx.scopeStores.map((s) => ({ ...s, settings: rows.find((r) => r.store_id === s.id) ?? null }));
}

/** Cashier columns the app may read (the PIN itself never leaves the database). */
export const CASHIER_COLS = 'employee_id, can_sell, is_supervisor, max_discount_pct, pin_set_at, locked_until';

export const UNITS = ['pcs', 'g', 'ml', 'kg', 'l', 'box', 'pair', 'pack'];

/** Public link to a product photo. */
export const photoUrl = (path: string | null | undefined) =>
  path ? sb.storage.from('pos-products').getPublicUrl(path).data.publicUrl : '';

/** The photo, or the emoji, or a plain tile. */
export const thumb = (p: Row, size = 40) =>
  p.photo_path
    ? `<img class="pthumb" src="${photoUrl(p.photo_path)}" alt="" width="${size}" height="${size}" loading="lazy">`
    : `<span class="pthumb emo" style="width:${size}px;height:${size}px">${p.emoji ? esc(p.emoji) : '📦'}</span>`;

/** "Aero Square · Black 52" */
export const variantLabel = (p: Row) => [p.variant_color, p.variant_size].filter(Boolean).join(' ');
