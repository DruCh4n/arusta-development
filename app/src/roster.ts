// Recommended Roster (spec 5.5). Pure functions: the page and the
// "Recommended vs Scheduled" report both call these, so they always agree.
//
// 1. Need per hour = one person for every N items sold that hour (default 8),
//    capped by the labour-cost limit, never below 1 inside the planned window.
// 2. The need curve is cut into layers; each layer becomes shifts of 5–8 hours on site.
//    8-hour shifts go to full-timers (FT, Captain), shorter ones to PT / JB.
// 3. Breaks follow the break rule and sit at the quietest hour that does not leave the bar short.

export interface Settings { itemsPerPerson: number; capPct: number; wage: Record<string, number>; leaveHours?: number }
export interface HourSales { hour: number; items: number; revenue: number }
export interface Shift {
  id: number; start: number; end: number;           // whole hours, end exclusive (may pass 24)
  employeeId: string | null; position: string;      // position used for the break rule and wage
  breaks: number[];                                  // break start hours
}
export interface DayPlan { window: [number, number] | null; need: number[]; items: number[]; revenue: number[]; shifts: Shift[] }

const FULL = ['FT', 'Captain'];
let nextId = 1;

/** Break rule (5.3), same as the database's break_count(). */
export function breakCount(position: string, minutes: number): number {
  if (minutes >= 16 * 60) return 2;
  if (['PT', 'JB', 'Intern'].includes(position) && minutes <= 4 * 60) return 0;
  if (['FT', 'Captain', 'HO'].includes(position) && minutes <= 5 * 60) return 0;
  return 1;
}

export const blendedWage = (s: Settings) => ((s.wage.FT ?? 0) + (s.wage.PT ?? 0)) / 2 || 1;

/** Planned window: 1 hour before opening to 1 hour after closing. */
export function planWindow(open: string | null, close: string | null, closed: boolean): [number, number] | null {
  if (closed || !open || !close) return null;
  const o = Number(open.slice(0, 2)), c = Number(close.slice(0, 2)) + (close.slice(3, 5) !== '00' ? 1 : 0);
  return [o - 1, (c <= o ? c + 24 : c) + 1];
}

export function needCurve(win: [number, number], sales: HourSales[], s: Settings) {
  const items: number[] = [], revenue: number[] = [], need: number[] = [];
  for (let h = win[0]; h < win[1]; h++) {
    const x = sales.find((r) => r.hour === h % 24);
    const it = x?.items ?? 0, rev = x?.revenue ?? 0;
    let n = Math.ceil(it / s.itemsPerPerson);
    const byCost = Math.floor((rev * s.capPct / 100) / blendedWage(s));
    n = Math.min(n, Math.max(1, byCost));
    items.push(it); revenue.push(rev); need.push(Math.max(1, n));
  }
  return { items, revenue, need };
}

/** Cut one run of hours [a, b) into shifts of 5–8 hours inside the window. */
function cut(a: number, b: number, win: [number, number]): [number, number][] {
  let len = b - a;
  if (len < 5) {                                   // too short: stretch to 5 h, later first
    const grow = 5 - len;
    const later = Math.min(grow, win[1] - b);
    b += later; a = Math.max(win[0], a - (grow - later));
    len = b - a;
    return [[a, b]];
  }
  if (len <= 8) return [[a, b]];
  const n = Math.ceil(len / 8);
  const size = Math.max(5, Math.ceil(len / n));
  const out: [number, number][] = [];
  for (let i = 0; i < n; i++) {
    const st = a + Math.round((i * (len - size)) / (n - 1));
    out.push([st, st + size]);
  }
  return out;
}

/** On-floor headcount per hour of the window. */
export function heads(win: [number, number], shifts: Shift[], countBreaks = true): number[] {
  const out: number[] = [];
  for (let h = win[0]; h < win[1]; h++) {
    out.push(shifts.filter((s) => s.start <= h && s.end > h && !(countBreaks && s.breaks.includes(h))).length);
  }
  return out;
}

/** (Re)place every shift's breaks: quietest hour, never leaving the bar short (or empty). */
export function placeBreaks(plan: DayPlan) {
  if (!plan.window) return;
  const [w0] = plan.window;
  const shifts = plan.shifts;
  shifts.forEach((s) => (s.breaks = []));
  for (const s of [...shifts].sort((a, b) => (b.end - b.start) - (a.end - a.start))) {
    const n = breakCount(s.position, (s.end - s.start) * 60);
    for (let k = 0; k < n; k++) {
      // Prefer the middle of the shift (not the first two hours or the last hour); widen to any
      // hour but the first and last when the middle would leave the bar short.
      const floor = (h: number) => shifts.filter((x) => x.start <= h && x.end > h && !x.breaks.includes(h)).length - 1;
      const score = (h: number) => {
        const i = h - w0, left = floor(h), need = plan.need[i] ?? 1;
        return left >= need ? 0 : left >= 1 ? 1 : 2;   // 0 fine · 1 short of the need · 2 nobody left
      };
      const middle: number[] = [];
      for (let h = s.start + 2; h < s.end - 1; h++) if (!s.breaks.includes(h)) middle.push(h);
      const wide: number[] = [];
      for (let h = s.start + 1; h < s.end; h++) if (!s.breaks.includes(h) && !middle.includes(h)) wide.push(h);
      const options = [...middle, ...wide];
      const mid = (s.start + s.end) / 2;
      options.sort((a, b) => score(a) - score(b) || Number(wide.includes(a)) - Number(wide.includes(b))
        || (plan.items[a - w0] ?? 0) - (plan.items[b - w0] ?? 0) || Math.abs(a - mid) - Math.abs(b - mid));
      s.breaks.push(options[0]);
    }
  }
}

export function recommend(win: [number, number] | null, sales: HourSales[], s: Settings, people: { id: string; position: string }[]): DayPlan {
  if (!win) return { window: null, need: [], items: [], revenue: [], shifts: [] };
  const { items, revenue, need } = needCurve(win, sales, s);
  const shifts: Shift[] = [];
  const max = Math.max(...need);
  for (let k = 1; k <= max; k++) {
    let runStart: number | null = null;
    for (let i = 0; i <= need.length; i++) {
      const on = i < need.length && need[i] >= k;
      if (on && runStart === null) runStart = i;
      if (!on && runStart !== null) {
        for (const [a, b] of cut(win[0] + runStart, win[0] + i, win)) {
          shifts.push({ id: nextId++, start: a, end: b, employeeId: null, position: b - a >= 8 ? 'FT' : 'PT', breaks: [] });
        }
        runStart = null;
      }
    }
  }
  // Long shifts first to full-timers, shorter ones to PT/JB; then anyone left.
  const pool = [...people];
  const take = (pred: (p: { position: string }) => boolean) => {
    const i = pool.findIndex(pred);
    return i < 0 ? null : pool.splice(i, 1)[0];
  };
  shifts.sort((a, b) => (b.end - b.start) - (a.end - a.start) || a.start - b.start);
  for (const sh of shifts) {
    const full = sh.end - sh.start >= 8;
    const p = take((x) => (full ? FULL.includes(x.position) : ['PT', 'JB'].includes(x.position)))
      ?? take((x) => (full ? true : !FULL.includes(x.position))) ?? take(() => true);
    if (p) { sh.employeeId = p.id; sh.position = p.position; }
  }
  shifts.sort((a, b) => a.start - b.start || a.end - b.end);
  const plan = { window: win, need, items, revenue, shifts };
  placeBreaks(plan);
  return plan;
}

export const paidHours = (sh: Shift) => sh.end - sh.start - breakCount(sh.position, (sh.end - sh.start) * 60);
export const planHours = (plan: DayPlan) => plan.shifts.reduce((t, sh) => t + paidHours(sh), 0);
export const planCost = (plan: DayPlan, s: Settings) => plan.shifts.reduce((t, sh) => t + paidHours(sh) * (s.wage[sh.position] ?? blendedWage(s)), 0);
export const planRevenue = (plan: DayPlan) => plan.revenue.reduce((a, b) => a + b, 0);
export const hh = (h: number) => `${String(h % 24).padStart(2, '0')}:00`;
