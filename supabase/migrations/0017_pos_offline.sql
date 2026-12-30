-- POS step 4: selling while the internet is down.
-- The till keeps its menu on the tablet and queues sales made offline. When the connection is back it sends them here:
-- each is priced again, put in the shift that was open when it was made, and kept even if the price changed meanwhile
-- (the customer already paid), with a "price check" flag for a manager.

alter table pos_sales add column if not exists sold_offline boolean not null default false;
alter table pos_sales add column if not exists till_total bigint;            -- what the offline till charged
alter table pos_sales add column if not exists price_mismatch boolean not null default false;

-- Offline sales are sent later, possibly after the cashier's session ended (shift closed, till locked, 14 hours).
-- Still only from the same tablet login, for a cashier who can sell, within 7 days.
create or replace function pos_session_offline(p_session uuid) returns pos_till_sessions
language plpgsql security definer set search_path = public as $$
declare s pos_till_sessions;
begin
  select * into s from pos_till_sessions where id = p_session and device_user = auth.uid() and started_at > now() - interval '7 days';
  if not found then raise exception 'This offline sale cannot be matched to a till session on this tablet.'; end if;
  if not pos_till_allowed(s.store_id) then raise exception 'Not allowed.'; end if;
  if not exists (select 1 from pos_cashiers where employee_id = s.employee_id and can_sell) then raise exception 'The cashier of this offline sale can no longer sell.'; end if;
  return s;
end $$;
revoke all on function pos_session_offline(uuid) from public, anon, authenticated;

create or replace function pos_create_sale(p_session uuid, p jsonb) returns jsonb
language plpgsql security definer set search_path = public as $$
declare
  v_offline boolean := coalesce((p ->> 'offline')::boolean, false);
  s pos_till_sessions := case when coalesce((p ->> 'offline')::boolean, false) then pos_session_offline(p_session) else pos_session(p_session) end;
  v_at timestamptz := least(now(), greatest(coalesce((p ->> 'sold_at')::timestamptz, now()), now() - interval '7 days'));
  v_mismatch boolean := false; v_till_total bigint := (p ->> 'expected_total')::bigint;
  sh uuid; g pos_settings; ss pos_store_settings; me pos_cashiers;
  it jsonb; pr pos_products; model pos_products; cat pos_categories; sp pos_store_prices;
  v_price bigint; v_qty int; v_sub bigint := 0;
  v_pct numeric := coalesce((p ->> 'discount_pct')::numeric, 0);
  v_approver uuid; v_err text; v_tax_pct numeric;
  v_disc bigint; v_net bigint; v_service bigint; v_tax bigint; v_pre bigint; v_total bigint; v_round bigint;
  v_paid bigint := 0; v_cash bigint := 0; v_noncash bigint := 0; pay jsonb;
  v_day date; v_n int; v_number text; v_sale uuid; v_existing uuid;
  lines jsonb := '[]'::jsonb;
begin
  -- The same sale sent twice (a retry after a lost connection) gives back the first one.
  if p ? 'client_id' then
    select id into v_existing from pos_sales where client_id = (p ->> 'client_id')::uuid;
    if found then return pos_sale_result(v_existing); end if;
  end if;
  v_day := (v_at at time zone 'Asia/Jakarta')::date;
  if v_offline then
    -- A sale made while the tablet was offline belongs to the shift that was open when it was made.
    select id into sh from pos_shifts where store_id = s.store_id and opened_at <= v_at and (closed_at is null or closed_at >= v_at)
    order by opened_at desc limit 1;
    if sh is null then sh := pos_open_shift_id(s.store_id); end if;
    if sh is null then raise exception 'No shift was open for this offline sale. Open a shift and it will be sent again.'; end if;
  else
    sh := pos_open_shift_id(s.store_id);
    if sh is null then raise exception 'Open a shift first.'; end if;
  end if;
  select * into g from pos_settings;
  select * into ss from pos_store_settings where store_id = s.store_id;
  select * into me from pos_cashiers where employee_id = s.employee_id;
  if jsonb_array_length(coalesce(p -> 'items', '[]'::jsonb)) = 0 then raise exception 'The cart is empty.'; end if;

  -- Price every line from the catalogue, never from the till.
  for it in select * from jsonb_array_elements(p -> 'items') loop
    select * into pr from pos_products where id = (it ->> 'product_id')::uuid;
    if not found or not pr.active then raise exception 'An item in the cart is no longer sold. Remove it and try again.'; end if;
    model := null;
    if pr.variant_of is not null then
      select * into model from pos_products where id = pr.variant_of;
      if not model.active or not model.on_menu then raise exception '% is no longer sold.', pr.name; end if;
    else
      if not pr.on_menu then raise exception '% is not sold on the till.', pr.name; end if;
      if exists (select 1 from pos_products where variant_of = pr.id and active) then raise exception 'Pick a version (colour / size) of %.', pr.name; end if;
    end if;
    select * into cat from pos_categories where id = coalesce(model.category_id, pr.category_id);
    if found and (not cat.active or (cat.shop_type is not null and cat.shop_type <> ss.shop_type)) then
      raise exception '% is not sold at this shop.', pr.name;
    end if;
    select * into sp from pos_store_prices where store_id = s.store_id and product_id = pr.id;
    if found and not sp.available then raise exception '% is not sold at this shop.', pr.name; end if;
    v_price := coalesce(sp.price, pr.price, model.price);
    v_qty := (it ->> 'quantity')::int;
    if v_qty is null or v_qty < 1 or v_qty > 999 then raise exception 'Check the quantity of %.', pr.name; end if;
    v_sub := v_sub + v_price * v_qty;
    lines := lines || jsonb_build_object('product_id', pr.id, 'name', pr.name,
      'variant', trim(concat_ws(' ', pr.variant_color, pr.variant_size)), 'sku', pr.sku,
      'quantity', v_qty, 'unit_price', v_price, 'line_total', v_price * v_qty);
  end loop;

  -- Discount: above the cashier's own limit needs a supervisor's PIN.
  if v_pct < 0 or v_pct > 100 then raise exception 'The discount must be between 0 and 100%%.'; end if;
  if v_pct > coalesce(me.max_discount_pct, 0) then
    v_approver := nullif(p ->> 'approver_id', '')::uuid;
    v_err := pos_approve(v_approver, p ->> 'approver_pin', v_pct);
    if v_err is not null then return jsonb_build_object('error', v_err, 'need_approval', true); end if;
  end if;

  v_tax_pct := coalesce(ss.tax_pct, g.tax_pct, 0);
  v_disc := round(v_sub * v_pct / 100);
  v_net := v_sub - v_disc;
  v_service := round(v_net * g.service_pct / 100);
  if g.prices_include_tax then
    v_tax := round((v_net + v_service) * v_tax_pct / (100 + v_tax_pct));
    v_pre := v_net + v_service;
  else
    v_tax := round((v_net + v_service) * v_tax_pct / 100);
    v_pre := v_net + v_service + v_tax;
  end if;
  v_total := round(v_pre::numeric / g.rounding) * g.rounding;
  v_round := v_total - v_pre;

  -- The till showed a different total: prices changed since it loaded. Nothing is saved.
  if v_offline and v_till_total is not null and v_till_total <> v_total then
    v_mismatch := true;   -- the money is already taken: keep the sale and flag it for a manager
  elsif p ? 'expected_total' and (p ->> 'expected_total')::bigint <> v_total then
    return jsonb_build_object('error', 'Prices changed since the till loaded. The cart now shows the new prices: check the total and pay again.',
      'price_changed', true, 'total', v_total);
  end if;

  for pay in select * from jsonb_array_elements(coalesce(p -> 'payments', '[]'::jsonb)) loop
    if (pay ->> 'amount')::bigint is null or (pay ->> 'amount')::bigint <= 0 then raise exception 'Each payment needs an amount.'; end if;
    case pay ->> 'method'
      when 'cash' then if not g.pay_cash then raise exception 'Cash is switched off in Shop Settings.'; end if;
                       v_cash := v_cash + (pay ->> 'amount')::bigint;
      when 'qris' then if not g.pay_qris then raise exception 'QRIS is switched off in Shop Settings.'; end if;
                       v_noncash := v_noncash + (pay ->> 'amount')::bigint;
      when 'transfer' then if not g.pay_transfer then raise exception 'Transfer is switched off in Shop Settings.'; end if;
                       v_noncash := v_noncash + (pay ->> 'amount')::bigint;
      when 'card' then if not g.pay_card then raise exception 'Card is switched off in Shop Settings.'; end if;
                       v_noncash := v_noncash + (pay ->> 'amount')::bigint;
      else raise exception 'Unknown payment method.';
    end case;
  end loop;
  v_paid := v_cash + v_noncash;
  if v_offline and (v_noncash > v_total or v_paid < v_total) then
    v_mismatch := true;
  elsif v_noncash > v_total then raise exception 'QRIS, transfer and card cannot be more than the total (only cash gives change).';
  elsif v_paid < v_total then raise exception 'Payment is Rp % short.', replace(to_char(v_total - v_paid, 'FM999,999,999,999'), ',', '.'); end if;

  insert into pos_sale_counters (store_id, day, n) values (s.store_id, v_day, 1)
  on conflict (store_id, day) do update set n = pos_sale_counters.n + 1 returning n into v_n;
  v_number := (select code from stores where id = s.store_id) || '-' || to_char(v_day, 'YYMMDD') || '-' || lpad(v_n::text, 4, '0');

  insert into pos_sales (client_id, number, store_id, shift_id, cashier_id, subtotal, discount_pct, discount, discount_approved_by,
    service_pct, service, tax_name, tax_pct, prices_include_tax, tax, rounding, total, paid, change, customer_name, note,
    created_at, sold_offline, till_total, price_mismatch)
  values ((p ->> 'client_id')::uuid, v_number, s.store_id, sh, s.employee_id, v_sub, v_pct, v_disc, v_approver,
    g.service_pct, v_service, g.tax_name, v_tax_pct, g.prices_include_tax, v_tax, v_round, v_total, v_paid, greatest(0, v_paid - v_total),
    left(coalesce(trim(p ->> 'customer_name'), ''), 80), left(coalesce(trim(p ->> 'note'), ''), 200),
    v_at, v_offline, case when v_offline then v_till_total end, v_mismatch)
  returning id into v_sale;

  insert into pos_sale_items (sale_id, product_id, name, variant, sku, quantity, unit_price, line_total)
  select v_sale, (l ->> 'product_id')::uuid, l ->> 'name', l ->> 'variant', l ->> 'sku', (l ->> 'quantity')::int,
         (l ->> 'unit_price')::bigint, (l ->> 'line_total')::bigint
  from jsonb_array_elements(lines) l;

  insert into pos_payments (sale_id, method, amount, reference)
  select v_sale, x ->> 'method', (x ->> 'amount')::bigint, left(coalesce(trim(x ->> 'reference'), ''), 60)
  from jsonb_array_elements(p -> 'payments') x;

  return pos_sale_result(v_sale);
end $$;
