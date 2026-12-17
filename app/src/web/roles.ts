export const roleNameOf = (r: string) =>
  (({ admin: 'Admin', pt: 'P&T (People & Talent)', ops_head: 'Ops Head', am: 'Area Manager', store_device: 'Store device', staff: 'Staff' }) as Record<string, string>)[r] ?? r;
