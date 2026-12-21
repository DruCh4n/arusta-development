"""Demo data: `python -m app.cli seed-demo --business all|kopi|optik --days N`.

Creates realistic shops with N days of history so every page has something to show:
  * Kopi Demo  — 3 branches, coffee menu with recipes, managers / cashiers / baristas, a shift per branch per day,
                 sales with a real daily rhythm (morning and lunch peaks, busier weekends), attendance with some
                 late or absent days, weekly deliveries sized from what was really used, transfers, waste, counts.
  * Optik Demo — 2 branches, frames, lenses, packages, customers, prescriptions, and glasses orders in every status.
  * Warung Coba — a fresh sign-up still on its free trial.

Everything is written through the app login (row-level security on), so the database rules still apply. History is
inserted in bulk with past timestamps; the stock trigger keeps the balances exactly as if it had happened live.
Never runs in production. A company whose code already exists is left alone.
"""
import random
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from sqlalchemy import create_engine, insert, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from . import tax as taxmod
from .actor import Actor
from .clock import WIB
from .config import settings
from .db import SessionLocal, set_company
from .models import (AttendanceLog, Branch, Customer, OpticalOrder, OpticalRemake, OpticalRemakeLine, Payment, Prescription, Product, Sale, SaleLine, Schedule,
                     Shift, StockDocument, StockDocumentLine, StockMovement, User)
from .services import branches, catalog, companies, optical, pos, purchasing, returns, shifts, stockdocs, users

PASSWORD = "demo12345"
PIN = "123456"
ADMIN_EMAIL = "admin@kasir.test"
CODES = {"kopi": "kopi-demo", "optik": "optik-demo", "trial": "coba-demo"}
MAX_DAYS = 120


class DemoRefused(RuntimeError):
    pass


def _owner_exec(sql: str, params: dict) -> None:
    """Billing columns and platform admins can only be changed by the table owner."""
    eng = create_engine(settings.owner_database_url, poolclass=NullPool)
    with eng.begin() as c:
        c.execute(text(sql), params)
    eng.dispose()


def ensure_admin() -> None:
    from .security import hash_secret

    _owner_exec("""insert into platform_admins (email, name, password_hash) values (:e, 'Admin Demo', :h)
                   on conflict (email) do nothing""", {"e": ADMIN_EMAIL, "h": hash_secret(PASSWORD)})


def _session(cid) -> Session:
    s = SessionLocal()
    set_company(s, cid)
    return s


def _exists(code: str) -> bool:
    with SessionLocal() as s:
        return not companies.code_available(s, code)


def _new_company(name: str, code: str, owner_email: str, branch: tuple[str, str], biz: str) -> tuple[uuid.UUID, Actor]:
    with SessionLocal() as s:
        cid = companies.create_company(s, None, name=name, code=code, owner_name="Pemilik Demo", owner_email=owner_email,
                                       owner_password=PASSWORD, branch_name=branch[0], branch_code=branch[1],
                                       business_type=biz)
        s.commit()
    with _session(cid) as s:
        oid = s.scalar(text("select id from users where role = 'owner'"))
    return cid, Actor(kind="user", id=oid, name="Pemilik Demo", role="owner", company_id=cid)


def _at(d: date, hh: int, mm: int = 0, ss: int = 0) -> datetime:
    return datetime.combine(d, time(hh, mm, ss), tzinfo=WIB)


# ── A small in-memory "shop" that writes rows in bulk at the end ─────────────
@dataclass
class Item:
    id: uuid.UUID
    name: str
    unit: str
    price: int
    tracks: bool
    recipe: list[tuple[uuid.UUID, Decimal]] = field(default_factory=list)


class Book:
    def __init__(self, cid: uuid.UUID, rng: random.Random, tax_mode: str, tax_rate: Decimal, tax_name: str):
        self.cid, self.rng = cid, rng
        self.tax = (tax_mode, tax_rate, tax_name)
        self.items: dict[uuid.UUID, Item] = {}
        self.rows: dict[str, list[dict]] = defaultdict(list)
        self.moves: list[dict] = []
        self.receipts: dict[tuple[uuid.UUID, date], int] = defaultdict(int)
        self.docnos: dict[tuple[str, date], int] = defaultdict(int)
        self.codes: dict[uuid.UUID, str] = {}
        self.usage: dict[tuple[uuid.UUID, uuid.UUID, date], Decimal] = defaultdict(Decimal)
        self.counts: list[tuple[datetime, uuid.UUID, list[uuid.UUID], uuid.UUID]] = []
        self.rates: dict[uuid.UUID, tuple[str, Decimal]] = {}  # staff commission per product

    def use(self, items: list[tuple[uuid.UUID, Decimal]]) -> dict[uuid.UUID, Decimal]:
        out: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
        for pid, q in items:
            it = self.items[pid]
            if it.tracks:
                out[pid] += q
            for comp, cq in it.recipe:
                out[comp] += q * cq
        return out

    def move(self, at, branch, pid, qty, kind, ref_type, ref_id, who, note=""):
        if qty:
            self.moves.append({"company_id": self.cid, "branch_id": branch, "product_id": pid, "quantity": qty,
                               "kind": kind, "ref_type": ref_type, "ref_id": ref_id, "note": note, "created_at": at,
                               "created_by": who})

    def shift(self, branch, user, opened: datetime, closed: datetime | None, opening=500_000) -> dict:
        s = {"id": uuid.uuid4(), "company_id": self.cid, "branch_id": branch, "user_id": user, "opened_at": opened,
             "opening_cash": opening, "closed_at": closed, "closed_by": user if closed else None,
             "counted_cash": None, "expected_cash": None, "close_note": "", "_cash": 0}
        self.rows["shifts"].append(s)
        return s

    def close(self, s: dict) -> None:
        if s["closed_at"] is None:
            return
        expected = s["opening_cash"] + s["_cash"]
        diff = self.rng.choice([0] * 8 + [-2_000, -5_000, 1_000, 500])
        s["expected_cash"], s["counted_cash"] = expected, max(0, expected + diff)
        s["close_note"] = "" if diff == 0 else ("Selisih kembalian" if diff < 0 else "Lebih receh")

    def pay(self, sale_id, shift: dict, at, method, amount, who) -> None:
        if amount <= 0:
            return
        tendered, ref = None, ""
        if method == "cash":
            tendered = amount if self.rng.random() < 0.4 else -(-amount // 50_000) * 50_000
            if tendered < amount:
                tendered = amount
            shift["_cash"] += amount
        elif method in ("transfer", "card"):
            ref = f"{self.rng.randint(100000, 999999)}"
        self.rows["payments"].append({"company_id": self.cid, "sale_id": sale_id, "shift_id": shift["id"], "method": method,
                                      "amount": amount, "tendered": tendered, "reference": ref, "created_at": at,
                                      "created_by": who})

    def sale(self, branch, shift: dict, cashier, at: datetime, lines: list[tuple[uuid.UUID, Decimal]], method: str,
             prices: dict | None = None, deposit: int | None = None, void: str | None = None, voider=None) -> dict:
        sid = uuid.uuid4()
        day = at.astimezone(WIB).date()
        self.receipts[(branch, day)] += 1
        no = f"{self.codes[branch]}-{day:%Y%m%d}-{self.receipts[(branch, day)]:04d}"
        subtotal = 0
        for i, (pid, q) in enumerate(lines):
            it = self.items[pid]
            price = (prices or {}).get(pid, it.price)
            tot = int(price * q)
            subtotal += tot
            ctype, cval = self.rates.get(pid, (None, None))
            com = 0 if ctype is None else int((Decimal(tot) * cval / 100 if ctype == "percent" else cval * q)
                                               .quantize(Decimal(1), rounding=ROUND_HALF_UP))
            self.rows["sale_lines"].append({"company_id": self.cid, "sale_id": sid, "line_no": i + 1, "product_id": pid,
                                            "name": it.name, "unit": it.unit, "quantity": q, "unit_price": price,
                                            "discount": 0, "total": tot, "commission": com})
        mode, rate, tname = self.tax
        t = taxmod.compute(subtotal, mode, rate)
        paid = t.total if deposit is None else deposit
        s = {"id": sid, "company_id": self.cid, "branch_id": branch, "shift_id": shift["id"], "cashier_id": cashier,
             "receipt_no": no, "status": "completed", "sold_at": at, "created_at": at, "subtotal": subtotal,
             "order_discount": 0, "tax": t.tax, "total": t.total, "paid": paid, "change_given": 0,
             "balance": t.total - paid, "tax_mode": mode, "tax_rate": rate, "tax_name": tname, "note": "",
             "offline": False, "price_mismatch": False, "void_reason": None, "voided_by": None, "voided_at": None}
        self.rows["sales"].append(s)
        self.pay(sid, shift, at, method, paid, cashier)
        for p in self.rows["payments"][-1:]:
            if p["sale_id"] == sid and p["tendered"]:
                s["change_given"] = p["tendered"] - p["amount"]
        used = self.use(lines)
        for pid, q in sorted(used.items()):
            self.move(at, branch, pid, -q, "sale", "sale", sid, cashier)
            self.usage[(branch, pid, day)] += q
        if void:
            self.void(s, at + timedelta(minutes=self.rng.randint(2, 30)), void, voider, used)
        return s

    def void(self, s: dict, at: datetime, reason: str, who, used=None) -> None:
        s["status"], s["void_reason"], s["voided_by"], s["voided_at"] = "void", reason, who, at
        for p in self.rows["payments"]:
            if p["sale_id"] == s["id"] and p["method"] == "cash":
                for sh in self.rows["shifts"]:
                    if sh["id"] == p["shift_id"]:
                        sh["_cash"] -= p["amount"]
        used = used if used is not None else self.use([(ln["product_id"], ln["quantity"]) for ln in self.rows["sale_lines"]
                                                      if ln["sale_id"] == s["id"]])
        for pid, q in sorted(used.items()):
            self.move(at, s["branch_id"], pid, q, "void", "sale", s["id"], who, reason)

    def doc(self, kind, branch, at: datetime, who, lines: dict[uuid.UUID, Decimal], to_branch=None, supplier="",
            reason="", unit_costs: dict | None = None) -> None:
        pre = {"receive": "RCV", "transfer": "TRF", "waste": "WST", "count": "OPN"}[kind]
        day = at.astimezone(WIB).date()
        key = (f"{pre}-{self.codes[branch]}", day)
        self.docnos[key] += 1
        did = uuid.uuid4()
        self.rows["stock_documents"].append({"id": did, "company_id": self.cid, "kind": kind,
                                             "number": f"{key[0]}-{day:%Y%m%d}-{self.docnos[key]:02d}", "branch_id": branch,
                                             "to_branch_id": to_branch, "supplier": supplier, "reason": reason,
                                             "note": "", "created_at": at, "created_by": who})
        for i, (pid, q) in enumerate(sorted(lines.items())):
            self.rows["stock_document_lines"].append({"company_id": self.cid, "document_id": did, "line_no": i + 1,
                                                      "product_id": pid, "quantity": q,
                                                      "unit_cost": (unit_costs or {}).get(pid), "system_qty": None,
                                                      "counted_qty": None})
            if kind == "receive":
                self.move(at, branch, pid, q, "receive", "stock_document", did, who)
            elif kind == "waste":
                self.move(at, branch, pid, -q, "waste", "stock_document", did, who, reason)
            elif kind == "transfer":
                self.move(at, branch, pid, -q, "transfer_out", "stock_document", did, who)
                self.move(at, to_branch, pid, q, "transfer_in", "stock_document", did, who)

    def count_later(self, at: datetime, branch, pids: list[uuid.UUID], who) -> None:
        self.counts.append((at, branch, pids, who))

    def write(self, db: Session) -> None:
        """Insert everything; counts are worked out last from the running balance at their time."""
        moves = sorted(self.moves, key=lambda m: m["created_at"])
        if self.counts:
            bal: dict[tuple, Decimal] = defaultdict(Decimal)
            out, i = [], 0
            for at, branch, pids, who in sorted(self.counts, key=lambda c: c[0]):
                while i < len(moves) and moves[i]["created_at"] <= at:
                    m = moves[i]
                    bal[(m["branch_id"], m["product_id"])] += m["quantity"]
                    out.append(m)
                    i += 1
                pre, day = f"OPN-{self.codes[branch]}", at.astimezone(WIB).date()
                self.docnos[(pre, day)] += 1
                did = uuid.uuid4()
                self.rows["stock_documents"].append({"id": did, "company_id": self.cid, "kind": "count",
                                                     "number": f"{pre}-{day:%Y%m%d}-{self.docnos[(pre, day)]:02d}",
                                                     "branch_id": branch, "to_branch_id": None, "supplier": "",
                                                     "reason": "", "note": "Stok opname rutin", "created_at": at,
                                                     "created_by": who})
                for n, pid in enumerate(pids):
                    system = bal[(branch, pid)]
                    off = Decimal(self.rng.choice([0, 0, 0, -1, -2, -3, 1])) / 100
                    counted = max(Decimal(0), (system * (1 + off)).quantize(Decimal(1)))
                    self.rows["stock_document_lines"].append({"company_id": self.cid, "document_id": did, "line_no": n + 1,
                                                              "product_id": pid, "quantity": None, "unit_cost": None,
                                                              "system_qty": system, "counted_qty": counted})
                    if counted != system:
                        m = {"company_id": self.cid, "branch_id": branch, "product_id": pid, "quantity": counted - system,
                             "kind": "adjust", "ref_type": "stock_document", "ref_id": did, "note": "opname",
                             "created_at": at, "created_by": who}
                        bal[(branch, pid)] += m["quantity"]
                        out.append(m)
            moves = out + moves[i:]
        for sh in self.rows["shifts"]:
            sh.pop("_cash", None)
        tables = [("shifts", Shift), ("sales", Sale), ("sale_lines", SaleLine), ("payments", Payment),
                  ("stock_documents", StockDocument), ("stock_document_lines", StockDocumentLine)]
        for key, model in tables:
            rows = self.rows.get(key)
            for start in range(0, len(rows or []), 2000):
                db.execute(insert(model.__table__), rows[start:start + 2000])
        for start in range(0, len(moves), 2000):
            db.execute(insert(StockMovement.__table__), moves[start:start + 2000])
        for (branch, day), n in self.receipts.items():
            db.execute(text("""insert into receipt_counters (company_id, branch_id, day, last_no) values (:c, :b, :d, :n)
                               on conflict (branch_id, day) do update set last_no = greatest(receipt_counters.last_no, :n)"""),
                       {"c": self.cid, "b": branch, "d": day, "n": n})
        for (pre, day), n in self.docnos.items():
            db.execute(text("""insert into doc_counters (company_id, prefix, day, last_no) values (:c, :p, :d, :n)
                               on conflict (company_id, prefix, day) do update set last_no = greatest(doc_counters.last_no, :n)"""),
                       {"c": self.cid, "p": pre, "d": day, "n": n})


def _commission(db, book: Book, items, ctype: str, value: str) -> None:
    """Demo commission rates, set straight on the products (the same rule the till uses)."""
    for it in items:
        p = db.get(Product, it.id)
        p.commission_type, p.commission_value = ctype, Decimal(value)
        book.rates[it.id] = (ctype, Decimal(value))


def _product(db, owner, book: Book, name, price, unit="pcs", tracks=False, min_stock="0", category=None, emoji=None,
             recipe: list[tuple[Item, str]] | None = None, sku=None) -> Item:
    data = {"name": name, "price": str(price), "unit": unit, "tracks_stock": tracks, "min_stock": min_stock,
            "category_id": str(category.id) if category else "", "emoji": emoji or "", "sku": sku or ""}
    if recipe:
        data["component_ids"] = [str(c.id) for c, _ in recipe]
        data["quantities"] = [q for _, q in recipe]
    p = catalog.create_product(db, owner, data)
    it = Item(p.id, name, unit, int(price), tracks, [(c.id, Decimal(q)) for c, q in (recipe or [])])
    book.items[p.id] = it
    return it


def _user(db, owner, name, role, branch_ids, email=None, username=None) -> uuid.UUID:
    data = {"name": name, "role": role, "branch_ids": [str(b) for b in branch_ids]}
    if email:
        data |= {"email": email, "password": PASSWORD}
    if username:
        data |= {"username": username, "pin": PIN}
    return users.create(db, owner, data).id


def _pack(q: Decimal, size: int) -> Decimal:
    return (q / size).to_integral_value(rounding=ROUND_CEILING) * size


# ── Attendance (shared) ─────────────────────────────────────────────────────
SHIFTS = {"pagi": (time(7, 0), time(15, 0)), "sore": (time(14, 0), time(22, 0))}


def _attendance(db: Session, cid, rng: random.Random, days: list[date], now: datetime,
                staff: list[tuple[uuid.UUID, uuid.UUID, str]], manager_of: dict[uuid.UUID, uuid.UUID]) -> None:
    """staff: (user, branch, 'pagi'|'sore'). Schedules for every day (one day off a week, two weeks ahead too),
    clock-ins by rotating QR, ~8% late, ~3% absent, now and then a manual entry for a forgotten clock-out."""
    sched, logs = [], []
    ahead = [days[-1] + timedelta(days=i) for i in range(1, 8)]
    for n, (uid, branch, kind) in enumerate(staff):
        off = n % 7
        start_t, end_t = SHIFTS[kind]
        for d in days + ahead:
            if d.weekday() == off:
                continue
            sched.append({"company_id": cid, "user_id": uid, "branch_id": branch, "day": d, "start_time": start_t,
                          "end_time": end_t, "updated_by": manager_of.get(branch)})
            if d > days[-1]:
                continue
            r = rng.random()
            if r < 0.03:
                continue  # absent
            s_at, e_at = _at(d, start_t.hour), _at(d, end_t.hour)
            late = rng.randint(16, 45) if r < 0.11 else 0
            t_in = s_at + timedelta(minutes=late or rng.randint(-12, 4), seconds=rng.randint(0, 59))
            t_out = e_at + timedelta(minutes=rng.randint(-3, 25), seconds=rng.randint(0, 59))
            if t_in > now:
                continue
            logs.append({"company_id": cid, "user_id": uid, "branch_id": branch, "kind": "in", "method": "qr", "at": t_in,
                         "reason": "", "created_at": t_in, "created_by": uid})
            if t_out > now:
                continue
            if rng.random() < 0.03 and manager_of.get(branch):
                logs.append({"company_id": cid, "user_id": uid, "branch_id": branch, "kind": "out", "method": "manual",
                             "at": e_at, "reason": "Lupa absen pulang", "created_at": e_at + timedelta(hours=14),
                             "created_by": manager_of[branch]})
            else:
                logs.append({"company_id": cid, "user_id": uid, "branch_id": branch, "kind": "out", "method": "qr",
                             "at": t_out, "reason": "", "created_at": t_out, "created_by": uid})
    db.execute(insert(Schedule.__table__), sched)
    logs.sort(key=lambda r: r["at"])
    for start in range(0, len(logs), 2000):
        db.execute(insert(AttendanceLog.__table__), logs[start:start + 2000])


# ── Kopi Demo ───────────────────────────────────────────────────────────────
HOURS = {7: 4, 8: 10, 9: 8, 10: 6, 11: 6, 12: 9, 13: 8, 14: 5, 15: 6, 16: 8, 17: 7, 18: 6, 19: 5, 20: 4, 21: 2}
WASTE_REASONS = ["Susu kedaluwarsa", "Croissant tidak laku", "Tumpah saat dibuat", "Cup rusak"]


def seed_kopi(days: int, code: str = CODES["kopi"], seed: int = 7) -> uuid.UUID | None:
    if _exists(code):
        return None
    rng = random.Random(seed)
    cid, owner = _new_company("Kopi Demo", code, f"owner@{code.replace('-', '')}.test", ("Sudirman", "SDR"), "coffee")
    _owner_exec("update companies set billing_exempt = true where id = :i", {"i": cid})
    with _session(cid) as db:
        companies.update_settings(db, owner, {"tax_mode": "exclusive", "tax_rate": "10", "tax_name": "PB1", "grace_minutes": "10",
                                              "receipt_header": "Kopi Demo\nTerima kasih sudah mampir!",
                                              "receipt_footer": "Wi-Fi: kopidemo / password: kopienak"})
        sdr = db.scalar(text("select id from branches"))
        db.execute(text("update branches set lat = -6.2088, lng = 106.8223, address = 'Jl. Jend. Sudirman No. 12, Jakarta' "
                        "where id = :i"), {"i": sdr})
        kmg = branches.create(db, owner, {"name": "Kemang", "code": "KMG", "address": "Jl. Kemang Raya No. 8, Jakarta",
                                          "lat": "-6.2607", "lng": "106.8137", "radius_m": "120"}).id
        bsd = branches.create(db, owner, {"name": "BSD", "code": "BSD", "address": "Jl. Pahlawan Seribu, Tangerang Selatan",
                                          "lat": "-6.3016", "lng": "106.6527", "radius_m": "150"}).id
        brs = [sdr, kmg, bsd]
        book = Book(cid, rng, "exclusive", Decimal("10"), "PB1")
        book.codes = {sdr: "SDR", kmg: "KMG", bsd: "BSD"}
        cat = {n: catalog.save_category(db, owner, None, {"name": n, "sort_order": i})
               for i, n in enumerate(("Kopi", "Non-kopi", "Makanan", "Bahan"))}
        beans = _product(db, owner, book, "Biji kopi house blend", 0, "gram", True, "2000", cat["Bahan"])
        milk = _product(db, owner, book, "Susu segar", 0, "ml", True, "4000", cat["Bahan"])
        aren = _product(db, owner, book, "Sirup gula aren", 0, "ml", True, "1000", cat["Bahan"])
        choco = _product(db, owner, book, "Cokelat bubuk", 0, "gram", True, "500", cat["Bahan"])
        tea = _product(db, owner, book, "Teh hitam", 0, "gram", True, "200", cat["Bahan"])
        cup = _product(db, owner, book, "Cup 12oz + tutup", 0, "pcs", True, "150", cat["Bahan"])
        menu = [
            (_product(db, owner, book, "Espresso", 18000, "cup", category=cat["Kopi"], emoji="☕",
                      recipe=[(beans, "18"), (cup, "1")]), 3),
            (_product(db, owner, book, "Americano", 22000, "cup", category=cat["Kopi"], emoji="☕",
                      recipe=[(beans, "18"), (cup, "1")]), 9),
            (_product(db, owner, book, "Kopi Susu Gula Aren", 25000, "cup", category=cat["Kopi"], emoji="🥤",
                      recipe=[(beans, "18"), (milk, "150"), (aren, "30"), (cup, "1")]), 22),
            (_product(db, owner, book, "Caffe Latte", 28000, "cup", category=cat["Kopi"], emoji="🥛",
                      recipe=[(beans, "18"), (milk, "200"), (cup, "1")]), 12),
            (_product(db, owner, book, "Cappuccino", 28000, "cup", category=cat["Kopi"], emoji="☕",
                      recipe=[(beans, "18"), (milk, "150"), (cup, "1")]), 8),
            (_product(db, owner, book, "Mocha", 32000, "cup", category=cat["Kopi"], emoji="🍫",
                      recipe=[(beans, "18"), (milk, "180"), (choco, "20"), (cup, "1")]), 5),
            (_product(db, owner, book, "Cokelat Panas", 25000, "cup", category=cat["Non-kopi"], emoji="🍫",
                      recipe=[(choco, "30"), (milk, "200"), (cup, "1")]), 6),
            (_product(db, owner, book, "Teh Tarik", 18000, "cup", category=cat["Non-kopi"], emoji="🍵",
                      recipe=[(tea, "5"), (milk, "100"), (cup, "1")]), 6),
            (_product(db, owner, book, "Croissant Mentega", 22000, "pcs", True, "6", cat["Makanan"], "🥐"), 8),
            (_product(db, owner, book, "Air Mineral", 8000, "botol", True, "12", cat["Makanan"], "💧"), 5),
            (_product(db, owner, book, "Pisang Goreng", 15000, "porsi", category=cat["Makanan"], emoji="🍌"), 6),
        ]
        croissant, water = menu[8][0], menu[9][0]
        _commission(db, book, [m for m, _ in menu if m.price >= 28000], "fixed", "1000")  # signature drinks
        # BSD sells croissants a little dearer
        catalog.save_branch_settings(db, owner, croissant.id, {f"seen_{bsd}": "1", f"avail_{bsd}": "on", f"price_{bsd}": "24000"})
        prices = {bsd: {croissant.id: 24000}}
        mgr1 = _user(db, owner, "Rudi Hartono", "manager", [sdr, kmg], email=f"manager@{code.replace('-', '')}.test",
                     username="manajer1")  # also has a PIN, to approve big discounts on the cashier screen
        mgr2 = _user(db, owner, "Maya Sari", "manager", [bsd], email=f"manager2@{code.replace('-', '')}.test")
        cashiers = {b: _user(db, owner, n, "cashier", [b], username=u)
                    for b, n, u in ((sdr, "Sari Wulandari", "kasir1"), (kmg, "Dimas Putra", "kasir2"), (bsd, "Lina Kusuma", "kasir3"))}
        baristas = [(_user(db, owner, n, "staff", [b], username=u), b, k)
                    for n, u, b, k in (("Dodi Saputra", "barista1", sdr, "pagi"), ("Eka Pratiwi", "barista2", sdr, "sore"),
                                       ("Fajar Nugroho", "barista3", kmg, "pagi"), ("Gita Lestari", "barista4", bsd, "pagi"))]
        db.commit()

        now = datetime.now(WIB)
        today = now.date()
        all_days = [today - timedelta(days=i) for i in range(days - 1, -1, -1)]
        managers = {sdr: mgr1, kmg: mgr1, bsd: mgr2}
        base = {sdr: 62, kmg: 48, bsd: 40}
        names = [m[0] for m in menu]
        weights = [m[1] for m in menu]
        methods, mweights = ["cash", "qris", "card", "transfer"], [40, 45, 10, 5]
        for di, d in enumerate(all_days):
            weekend = d.weekday() >= 5
            for b in brs:
                cashier = cashiers[b]
                open_at = _at(d, 6, 50, rng.randint(0, 59))
                live = d == today
                sh = book.shift(b, cashier, open_at, None if live else _at(d, 22, 5, rng.randint(0, 59)))
                n_day = base[b] * (1.25 if weekend else 1.0) * (0.9 + 0.2 * di / max(1, days)) * rng.uniform(0.85, 1.15)
                total_w = sum(HOURS.values())
                for hh, w in HOURS.items():
                    n = int(round(n_day * w / total_w + rng.uniform(-0.6, 0.6)))
                    for _ in range(max(0, n)):
                        at = _at(d, hh, rng.randint(0, 59), rng.randint(0, 59))
                        if at > now:
                            continue
                        lines: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
                        for it in rng.choices(names, weights, k=rng.choices([1, 2, 3, 4], [55, 28, 12, 5])[0]):
                            lines[it.id] += 1
                        void = "Salah input menu" if rng.random() < 0.004 else None
                        book.sale(b, sh, cashier, at, list(lines.items()), rng.choices(methods, mweights)[0],
                                  prices.get(b), void=void, voider=managers[b])
                book.close(sh)
        # Deliveries sized from real usage: each one tops the shelf up to what the coming days need plus a
        # little safety stock (weekly for ingredients, every 2 days for croissants and water).
        plans = [({beans.id: 1000, milk.id: 1000, aren.id: 1000, choco.id: 500, tea.id: 250, cup.id: 50}, 7,
                  _at, (6, 30), "CV Sumber Kopi Nusantara", None),
                 ({croissant.id: 6, water.id: 24}, 2, _at, (6, 40), "Roti & Air Segar", {croissant.id: 11000, water.id: 3000})]
        # Now and then the main branch helps the others out (counted as "used" there when planning deliveries).
        for b in (kmg, bsd):
            for di, d in enumerate(all_days):
                if di % 10 == 4 and d != today:
                    moved = {beans.id: Decimal(1000), cup.id: Decimal(100)}
                    book.doc("transfer", sdr, _at(d, 10, 15), mgr1, moved, to_branch=b)
                    for pid, q in moved.items():
                        book.usage[(sdr, pid, d)] += q
                        book.usage[(b, pid, d)] -= q
        for b in brs:
            onhand: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
            for di, d in enumerate(all_days):
                for packs, every, _, (hh, mm), supplier, costs in plans:
                    if di % every:
                        continue
                    lines = {}
                    for pid, pack in packs.items():
                        need = sum(book.usage[(b, pid, d + timedelta(days=k))] for k in range(every))
                        want = need * Decimal("1.1") + pack - onhand[pid]
                        if want > 0:
                            lines[pid] = _pack(want, pack)
                            onhand[pid] += lines[pid]
                    if lines:
                        book.doc("receive", b, _at(d, hh, mm), managers[b], lines, supplier=supplier, unit_costs=costs)
                for pid in list(onhand):
                    onhand[pid] = max(Decimal(0), onhand[pid] - book.usage[(b, pid, d)])
                if d.weekday() == 6 and d != today:
                    w = {croissant.id: Decimal(rng.randint(1, 3)), milk.id: Decimal(rng.choice([250, 500]))}
                    w = {k: min(v, onhand[k]) for k, v in w.items() if onhand[k] > 0}
                    if w:
                        for k, v in w.items():
                            onhand[k] -= v
                        book.doc("waste", b, _at(d, 21, 50), managers[b], w, reason=rng.choice(WASTE_REASONS[:2]))
                if di % 14 == 6 and d != today:
                    book.count_later(_at(d, 22, 15), b, [beans.id, milk.id, cup.id, croissant.id, water.id], managers[b])
        book.write(db)
        _attendance(db, cid, rng, all_days, now,
                    [(cashiers[b], b, "pagi") for b in brs] + baristas, managers)
        db.commit()
        _demo_returns(db, owner, now)
        _demo_cash(db, owner)
        _demo_discounts(db, cid, cashiers[sdr], sdr)
        _demo_purchase_orders(db, owner, sdr, kmg, bsd, today)
    return cid


def _demo_purchase_orders(db: Session, owner: Actor, sdr, kmg, bsd, today: date) -> None:
    """Three supplier orders: one sent and late (Sudirman), one half delivered (Kemang), one draft (BSD)."""
    pid = {n: i for n, i in db.execute(text("select name, id from products where tracks_stock and variant_of is null")).all()}

    def order(branch, supplier, phone, due, items, note=""):
        po = purchasing.create(db, owner, {"branch_id": str(branch), "supplier": supplier, "supplier_phone": phone,
                                           "expected_on": due.isoformat(), "note": note,
                                           "product_ids": [str(pid[n]) for n, _, _ in items],
                                           "quantities": [q for _, q, _ in items], "unit_costs": [c for _, _, c in items]})
        db.commit()
        return po

    late = order(sdr, "CV Sumber Kopi Nusantara", "0812 1111 2222", today - timedelta(days=1),
                 [("Biji kopi house blend", "5000", "260"), ("Susu segar", "10000", "20")], "Kirim pagi sebelum jam 9")
    purchasing.set_status(db, owner, late.id, "send")
    part = order(kmg, "CV Sumber Kopi Nusantara", "0812 1111 2222", today + timedelta(days=1),
                 [("Biji kopi house blend", "3000", "260"), ("Cup 12oz + tutup", "500", "1200")])
    purchasing.set_status(db, owner, part.id, "send")
    db.commit()
    stockdocs.create(db, owner, "receive", {"branch_id": str(kmg), "purchase_order_id": str(part.id),
                                            "product_ids": [str(pid["Biji kopi house blend"]), str(pid["Cup 12oz + tutup"])],
                                            "quantities": ["2000", "500"], "unit_costs": ["260", "1200"],
                                            "note": "Biji kopi baru datang 2 kg, sisanya menyusul"})
    db.commit()
    order(bsd, "Roti & Air Segar", "0813 3333 4444", today + timedelta(days=2),
          [("Croissant Mentega", "24", "11000"), ("Air Mineral", "48", "3000")])


def _demo_discounts(db: Session, cid, cashier_id, branch_id) -> None:
    """Two sales today with a discount above the cashier's 10% limit, approved by manajer1's PIN."""
    who = Actor(kind="user", id=cashier_id, name="Sari Wulandari", role="cashier", company_id=cid, branch_ids={branch_id})
    menu = db.execute(text("select id, price from products where price >= 20000 and active and variant_of is null "
                           "and not exists (select 1 from products v where v.variant_of = products.id) "
                           "order by price limit 2")).all()
    for (pid, price), (qty, note) in zip(menu, ((3, "Pelanggan tetap, diskon 20%"), (2, "Kompensasi pesanan telat"))):
        gross = int(price) * qty
        pos.create_sale(db, who, {"id": str(uuid.uuid4()), "note": note, "order_discount": str(gross // 5),
                                  "lines": [{"product_id": str(pid), "quantity": qty}], "payment": {"method": "qris"},
                                  "approval": {"username": "manajer1", "pin": PIN}})
    db.commit()


def _demo_cash(db: Session, owner: Actor) -> None:
    """Cash in / out on today's open shifts: change topped up in the morning, ice bought at midday."""
    for i, sid in enumerate(db.execute(text("select id from shifts where closed_at is null order by opened_at")).scalars()):
        shifts.add_cash_move(db, owner, sid, {"kind": "in", "amount": "100000", "reason": "Tambah uang kembalian dari brankas"})
        if i == 0:
            shifts.add_cash_move(db, owner, sid, {"kind": "out", "amount": "25000", "reason": "Beli es batu 2 kantong"})
    db.commit()


def _demo_returns(db: Session, owner: Actor, now: datetime) -> None:
    """Two customer returns made today on recent sales (transfer / QRIS refunds, so no open shift is needed)."""
    picks = [("transfer", "Pesanan salah, pelanggan minta refund", True, "TRF 0912"),
             ("qris", "Minuman tumpah sebelum diminum", False, "")]
    sales = db.execute(text("""select s.id from sales s where s.status = 'completed' and s.balance = 0
                               and s.sold_at between :a and :b
                               and not exists (select 1 from optical_orders o where o.sale_id = s.id)
                               and (select count(*) from sale_lines l where l.sale_id = s.id) >= 2
                               order by s.sold_at desc limit :n"""),
                       {"a": now - timedelta(days=6), "b": now - timedelta(days=1), "n": len(picks)}).scalars().all()
    for sid, (method, reason, restock, ref) in zip(sales, picks):
        sale = db.get(Sale, sid)
        ln = sale.lines[0]
        returns.create_return(db, owner, sid, {"reason": reason, "method": method, "reference": ref, "restock": restock,
                                               "quantities": {str(ln.id): "1"}})
    db.commit()


# ── Optik Demo ──────────────────────────────────────────────────────────────
FIRST = ["Andi", "Budi", "Citra", "Dewi", "Eko", "Fitri", "Gilang", "Hana", "Indra", "Joko", "Kartika", "Lukman", "Mega",
         "Nanda", "Oki", "Putri", "Rizky", "Sinta", "Taufik", "Umi", "Vina", "Wahyu", "Yuni", "Zaki"]
LAST = ["Wijaya", "Santoso", "Pratama", "Lestari", "Nugroho", "Rahma", "Saputra", "Hidayat", "Kusuma", "Permata"]


def _rx(rng: random.Random, older: bool) -> dict:
    def q(lo, hi):
        return Decimal(rng.randint(int(lo * 4), int(hi * 4))) / 4
    sph_r = q(-4.5, 1.5)
    out = {}
    for eye in ("od", "os"):
        sph = sph_r + q(-0.75, 0.75)
        cyl = q(-1.5, 0) if rng.random() < 0.55 else Decimal(0)
        out |= {f"{eye}_sph": sph, f"{eye}_cyl": cyl or None, f"{eye}_axis": rng.choice(range(0, 181, 5)) if cyl else None,
                f"{eye}_add": q(1, 2.5) if older else None}
    out["pd"] = Decimal(rng.randint(116, 140)) / 2
    return out


def seed_optik(days: int, code: str = CODES["optik"], seed: int = 11) -> uuid.UUID | None:
    if _exists(code):
        return None
    rng = random.Random(seed)
    cid, owner = _new_company("Optik Demo", code, f"owner@{code.replace('-', '')}.test", ("Kelapa Gading", "KGD"), "optical")
    _owner_exec("update companies set billing_exempt = true where id = :i", {"i": cid})
    with _session(cid) as db:
        companies.update_settings(db, owner, {"tax_mode": "none", "tax_rate": "0", "tax_name": "", "grace_minutes": "10",
                                              "feature_optical": "on", "receipt_header": "Optik Demo\nMelihat lebih jelas",
                                              "receipt_footer": "Garansi frame 6 bulan, lensa 3 bulan."})
        kgd = db.scalar(text("select id from branches"))
        db.execute(text("update branches set lat = -6.1588, lng = 106.9056, address = 'Mall Kelapa Gading 3, Lt. 1' where id = :i"),
                   {"i": kgd})
        bks = branches.create(db, owner, {"name": "Bekasi", "code": "BKS", "address": "Jl. Ahmad Yani No. 5, Bekasi",
                                          "lat": "-6.2383", "lng": "106.9756", "radius_m": "100"}).id
        brs = [kgd, bks]
        book = Book(cid, rng, "none", Decimal("0"), "")
        book.codes = {kgd: "KGD", bks: "BKS"}
        cat = {n: catalog.save_category(db, owner, None, {"name": n, "sort_order": i})
               for i, n in enumerate(("Paket", "Frame", "Lensa", "Aksesoris"))}
        frames = [_product(db, owner, book, n, p, "pcs", True, "2", cat["Frame"], "👓", sku=s)
                  for n, p, s in (("Frame Titan Classic", 650000, "FR-TC01"), ("Frame Acetate Bold", 450000, "FR-AB02"),
                                  ("Frame Rimless Air", 850000, "FR-RA03"), ("Frame Anak Flexi", 300000, "FR-AF04"),
                                  ("Frame Metal Round", 400000, "FR-MR05"))]
        lenses = [_product(db, owner, book, n, p, "pcs", True, "4", cat["Lensa"], "🔍", sku=s)
                  for n, p, s in (("Lensa 1.56 Anti Radiasi", 175000, "LN-156AR"), ("Lensa 1.61 Tipis", 275000, "LN-161"),
                                  ("Lensa 1.67 Super Tipis", 425000, "LN-167"), ("Lensa Progresif", 900000, "LN-PRG"),
                                  ("Lensa Photochromic", 450000, "LN-PHC"))]
        pkgs = [_product(db, owner, book, n, p, "set", category=cat["Paket"], emoji="🎁", recipe=[(f, "1"), (ln, "2")])
                for n, p, f, ln in (("Paket Hemat (Metal + 1.56)", 650000, frames[4], lenses[0]),
                                    ("Paket Anak (Flexi + 1.56)", 520000, frames[3], lenses[0]),
                                    ("Paket Premium (Titan + 1.67)", 1350000, frames[0], lenses[2]))]
        # One frame model in several colours and sizes: each variant has its own stock.
        bold = frames[1]
        catalog.add_variants(db, owner, bold.id, {"colors": "Hitam, Havana, Merah Marun", "sizes": "50, 53", "sku_prefix": "FR-AB02",
                                                  "min_stock": "1"})
        del book.items[bold.id]
        variants = []
        for v in catalog.variants(db, bold.id):
            variants.append(Item(v.id, v.name, v.unit, v.price, True, []))
            book.items[v.id] = variants[-1]
        frame_groups = [[f] for f in frames if f is not bold] + [variants]
        frames = [f for f in frames if f is not bold] + variants
        acc = [_product(db, owner, book, n, p, u, True, m, cat["Aksesoris"], e)
               for n, p, u, m, e in (("Kain Lap Microfiber", 15000, "pcs", "10", "🧽"), ("Cairan Pembersih 60 ml", 35000, "botol", "6", "🧴"),
                                     ("Kacamata Hitam Polarized", 350000, "pcs", "2", "🕶️"), ("Softlens Bulanan (sepasang)", 120000, "pasang", "6", "👁️"))]
        db.get(Product, acc[3].id).repurchase_days = 30  # monthly contact lenses: remind to buy again
        _commission(db, book, pkgs, "percent", "3")
        _commission(db, book, lenses, "fixed", "10000")
        mgr = _user(db, owner, "Hendra Gunawan", "manager", brs, email=f"manager@{code.replace('-', '')}.test")
        cashiers = {kgd: _user(db, owner, "Rina Anggraini", "cashier", [kgd], username="kasir1"),
                    bks: _user(db, owner, "Tono Wibowo", "cashier", [bks], username="kasir2")}
        ro = _user(db, owner, "Sinta (RO)", "staff", [kgd], username="ro1")
        lab_ids = [optical.save_lab(db, owner, None, {"name": n, "phone": ph, "notes": nt}).id
                   for n, ph, nt in (("Lab Optima Jaya", "0215550101", "Lensa stok & progresif, ambil tiap sore"),
                                     ("Lab Visi Presisi", "0215550202", "Lensa khusus / silinder tinggi"))]
        db.commit()

        now = datetime.now(WIB)
        today = now.date()
        all_days = [today - timedelta(days=i) for i in range(days - 1, -1, -1)]
        # Customers + prescriptions (append-only: some have an older and a newer one).
        custs, rxs = [], []
        phones = set()
        for i in range(max(12, min(60, days * 2))):
            name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
            phone = f"08{rng.randint(11, 59)}{rng.randint(10000000, 99999999)}"
            if phone in phones:
                continue
            phones.add(phone)
            birth = date(rng.randint(1958, 2014), rng.randint(1, 12), rng.randint(1, 28))
            c = {"id": uuid.uuid4(), "company_id": cid, "name": name, "phone": phone, "birth_date": birth,
                 "notes": rng.choice(["", "", "", "Suka frame ringan", "Kerja depan komputer", "Pelanggan lama"]),
                 "created_at": _at(all_days[0], 10) - timedelta(days=rng.randint(0, 400)), "created_by": cashiers[kgd]}
            custs.append(c)
            older = birth.year < 1980
            for k in range(rng.choice([1, 1, 2])):
                when = c["created_at"] + timedelta(days=200 * k, hours=1)
                exam = rng.random() < 0.6
                rxs.append({"id": uuid.uuid4(), "company_id": cid, "customer_id": c["id"], **_rx(rng, older),
                            "source": "exam" if exam else "external", "examiner": "Sinta (RO)" if exam else "",
                            "notes": "" if exam else "Resep dr. Ani, Sp.M", "created_at": min(when, now - timedelta(days=1)),
                            "created_by": ro if exam else cashiers[kgd]})
        db.execute(insert(Customer.__table__), custs)
        db.execute(insert(Prescription.__table__), rxs)
        latest_rx = {}
        for r in sorted(rxs, key=lambda r: r["created_at"]):
            latest_rx[r["customer_id"]] = r["id"]

        orders, shifts_by_day = [], {}
        for d in all_days:
            for b in brs:
                live = d == today
                sh = book.shift(b, cashiers[b], _at(d, 9, 50), None if live else _at(d, 21, 10))
                shifts_by_day[(b, d)] = sh
        for di, d in enumerate(all_days):
            for b in brs:
                sh = shifts_by_day[(b, d)]
                for _ in range(rng.choice([0, 1, 1, 2, 2, 3]) + (1 if d.weekday() >= 5 else 0)):
                    at = _at(d, rng.randint(10, 20), rng.randint(0, 59))
                    if at > now:
                        continue
                    c = rng.choice(custs)
                    lens_only = rng.random() < 0.08  # contact lenses only (no lab), for the rebuy reminders
                    if lens_only:
                        lines = [(acc[3].id, Decimal(rng.choice([1, 1, 1, 3])))]
                    elif rng.random() < 0.55:
                        lines = [(rng.choice(pkgs).id, Decimal(1))]
                    else:
                        lens = rng.choice(lenses)
                        lines = [(rng.choice(rng.choice(frame_groups)).id, Decimal(1)), (lens.id, Decimal(2))]
                    if rng.random() < 0.3 and not lens_only:
                        lines.append((acc[1].id, Decimal(1)))
                    total = sum(book.items[p].price * int(q) for p, q in lines)
                    dp = rng.choice([0, total // 2, total // 2, -(-total * 3 // 10 // 50000) * 50000, total])
                    dp = min(dp, total)
                    method = rng.choice(["cash", "qris", "transfer", "card"])
                    s = book.sale(b, sh, cashiers[b], at, lines, method, deposit=dp)
                    promised = d + timedelta(days=rng.choice([2, 3, 3, 5, 7]))
                    age = (today - d).days
                    o = {"id": uuid.uuid4(), "company_id": cid, "branch_id": b, "customer_id": c["id"],
                         "prescription_id": latest_rx.get(c["id"]), "sale_id": s["id"], "promised_date": promised,
                         "notes": rng.choice(["", "", "Lensa anti radiasi", "Tinggi fitting 18 mm", "Minta frame dikencangkan"]),
                         "created_at": at, "created_by": cashiers[b], "updated_at": at, "ready_at": None,
                         "picked_up_at": None, "cancelled_at": None, "cancel_reason": None, "status": "ordered",
                         "lab_id": None, "lab_sent_on": None, "lab_due_on": None, "lab_received_on": None, "lab_cost": None,
                         "lab_note": ""}
                    r = rng.random()
                    if age > 6 and r < 0.06 or age <= 6 and r < 0.03:
                        o["status"], o["cancelled_at"] = "cancelled", at + timedelta(days=1, hours=1)
                        o["cancel_reason"] = rng.choice(["Pelanggan berubah pikiran", "Resep berubah, buat pesanan baru"])
                        o["updated_at"] = o["cancelled_at"]
                        book.void(s, o["cancelled_at"], o["cancel_reason"], mgr)
                    else:
                        ready_day = promised - timedelta(days=rng.choice([0, 0, 1])) + timedelta(days=rng.choice([0] * 6 + [2]))
                        ready_at = _at(ready_day, 15, rng.randint(0, 59))
                        if ready_at <= now:
                            o["status"], o["ready_at"], o["updated_at"] = "ready", ready_at, ready_at
                            pick_day = ready_day + timedelta(days=rng.choice([0, 1, 1, 2, 4]))
                            pick_at = _at(pick_day, rng.randint(11, 19), rng.randint(0, 59))
                            if pick_at <= now and rng.random() < 0.92:
                                if s["balance"] > 0:
                                    psh = shifts_by_day.get((b, pick_day)) or sh
                                    book.pay(s["id"], psh, pick_at, rng.choice(["cash", "qris"]), s["balance"], cashiers[b])
                                    s["paid"], s["balance"] = s["total"], 0
                                o["status"], o["picked_up_at"], o["updated_at"] = "picked_up", pick_at, pick_at
                        elif _at(d, 0) + timedelta(days=1) <= now and rng.random() < 0.6:
                            o["status"], o["updated_at"] = "in_progress", at + timedelta(hours=20)
                    # Most lenses go to an outside lab the day after the order.
                    sent = d + timedelta(days=1)
                    if o["status"] in ("in_progress", "ready", "picked_up") and sent <= today and rng.random() < 0.85 and not lens_only:
                        o["lab_id"] = rng.choices(lab_ids, [3, 1])[0]
                        o["lab_sent_on"] = sent
                        o["lab_due_on"] = max(sent, min(promised - timedelta(days=1), sent + timedelta(days=rng.choice([1, 2, 3]))))
                        if o["status"] != "in_progress":
                            o["lab_received_on"] = min(max(sent, o["ready_at"].date() - timedelta(days=rng.choice([0, 0, 1]))), today)
                        if o["status"] != "in_progress" or rng.random() < 0.6:
                            o["lab_cost"] = rng.choice([45000, 60000, 75000, 90000, 120000, 150000])
                    orders.append(o)
                # walk-in sales of accessories
                for _ in range(rng.choice([0, 1, 1, 2])):
                    at = _at(d, rng.randint(10, 20), rng.randint(0, 59))
                    if at <= now:
                        a = rng.choices(acc, [5, 4, 1, 2])[0]
                        book.sale(b, sh, cashiers[b], at, [(a.id, Decimal(1))], rng.choice(["cash", "qris"]))
        # Two older contact-lens buyers (before the history window), so rebuy reminders are due today.
        for k, c in zip((26, 33), rng.sample(custs, 2)):
            d, b = today - timedelta(days=k), kgd
            sh = book.shift(b, cashiers[b], _at(d, 9, 50), _at(d, 21, 10))
            at = _at(d, 14, k)
            price = book.items[acc[3].id].price
            s_ = book.sale(b, sh, cashiers[b], at, [(acc[3].id, Decimal(1))], "qris", deposit=price)
            orders.append({"id": uuid.uuid4(), "company_id": cid, "branch_id": b, "customer_id": c["id"],
                           "prescription_id": latest_rx.get(c["id"]), "sale_id": s_["id"], "promised_date": d,
                           "notes": "", "created_at": at, "created_by": cashiers[b], "updated_at": at + timedelta(hours=1),
                           "ready_at": at + timedelta(minutes=30), "picked_up_at": at + timedelta(hours=1),
                           "cancelled_at": None, "cancel_reason": None, "status": "picked_up", "lab_id": None,
                           "lab_sent_on": None, "lab_due_on": None, "lab_received_on": None, "lab_cost": None, "lab_note": ""})
        # A few remakes / warranty jobs: no new sale, but the lenses or frame come off stock again.
        remakes, remake_lines = [], []
        done = sorted((o for o in orders if o["status"] in ("ready", "picked_up") and o["lab_id"]), key=lambda o: o["ready_at"])
        picks = done[-1:] + rng.sample(done[:-1], min(3, len(done) - 1)) if done else []
        jobs = [("remake", "Lab salah gosok silinder lensa kiri", True), ("warranty", "Engsel frame patah", False),
                ("remake", "Tinggi fitting kurang pas, lensa diganti", True), ("warranty", "Coating lensa mengelupas", True)]
        for n, (o, (kind, reason, needs_lab)) in enumerate(zip(picks, jobs)):
            at = min(o["ready_at"] + timedelta(days=rng.choice([1, 2, 3]), hours=1), now - timedelta(hours=2))
            r = {"id": uuid.uuid4(), "company_id": cid, "order_id": o["id"], "branch_id": o["branch_id"], "kind": kind,
                 "reason": reason, "status": "open" if n == 0 else "done", "lab_id": None, "lab_sent_on": None,
                 "lab_due_on": None, "lab_received_on": None, "lab_cost": None, "lab_note": "", "created_at": at,
                 "created_by": mgr, "updated_at": at, "ready_at": None, "done_at": None}
            if needs_lab:
                item, q = rng.choice(lenses), Decimal(2)
                r["lab_id"], r["lab_sent_on"] = o["lab_id"], at.date()
                r["lab_due_on"] = at.date() + timedelta(days=2)
                r["lab_cost"] = 0 if n == 0 else rng.choice([45000, 60000])  # the first is the lab's own mistake: free
                r["lab_note"] = "Gratis, kesalahan lab" if r["lab_cost"] == 0 else ""
            else:
                item, q = rng.choice(frames), Decimal(1)
            if r["status"] == "done":
                if r["lab_sent_on"]:
                    r["lab_received_on"] = min(r["lab_due_on"], today)
                r["ready_at"] = r["done_at"] = r["updated_at"] = min(at + timedelta(days=3), now - timedelta(hours=1))
            remakes.append(r)
            remake_lines.append({"id": uuid.uuid4(), "company_id": cid, "remake_id": r["id"], "product_id": item.id,
                                 "name": item.name, "quantity": q})
            for pid, used in book.use([(item.id, q)]).items():
                book.move(at, o["branch_id"], pid, -used, "remake", "remake", r["id"], mgr, reason)
                book.usage[(o["branch_id"], pid, at.date())] += used
        # Deliveries every 10 days, sized from what the next 10 days really used, plus some shelf stock.
        for b in brs:
            for di, d in enumerate(all_days):
                if di % 10 == 0:
                    lines = {}
                    for it in frames + lenses + acc:
                        need = sum(book.usage[(b, it.id, d + timedelta(days=k))] for k in range(10))
                        lines[it.id] = (need * Decimal("1.2")).to_integral_value(rounding=ROUND_CEILING) + rng.randint(2, 5)
                    costs = {it.id: it.price * pct // 100 for group, pct in ((frames, 40), (lenses, 30), (acc, 45)) for it in group}
                    book.doc("receive", b, _at(d, 9, 15), mgr, lines, supplier="PT Lensa Optima", unit_costs=costs)
        # Make sure the board shows every status, including a late one.
        if orders:
            open_orders = [o for o in orders if o["status"] in ("ordered", "in_progress")]
            if open_orders:
                o = min(open_orders, key=lambda o: o["created_at"])
                o["promised_date"] = min(o["promised_date"], today - timedelta(days=1))
            # ... and one order the lab is late with.
            at_lab = [o for o in orders if o["status"] == "in_progress" and o["lab_sent_on"] and o["lab_sent_on"] <= today - timedelta(days=2)]
            if at_lab:
                o = at_lab[0]
                o["lab_due_on"] = max(o["lab_sent_on"], today - timedelta(days=1))
        for sh in book.rows["shifts"]:
            book.close(sh)
        book.write(db)
        if orders:
            db.execute(insert(OpticalOrder.__table__), orders)
        if remakes:
            db.execute(insert(OpticalRemake.__table__), remakes)
            db.execute(insert(OpticalRemakeLine.__table__), remake_lines)
        _attendance(db, cid, rng, all_days, now, [(cashiers[kgd], kgd, "pagi"), (cashiers[bks], bks, "pagi"),
                                                  (ro, kgd, "pagi")], {kgd: mgr, bks: mgr})
        db.commit()
    return cid


# ── A company still on its free trial ───────────────────────────────────────
def seed_trial(code: str = CODES["trial"]) -> uuid.UUID | None:
    if _exists(code):
        return None
    cid, owner = _new_company("Warung Coba", code, f"owner@{code.replace('-', '')}.test", ("Pusat", "PST"), "restaurant")
    _owner_exec("update companies set trial_ends_at = now() + interval '5 days', created_at = now() - interval '9 days' "
                "where id = :i", {"i": cid})
    with _session(cid) as db:
        for n, p, e in (("Nasi Goreng Spesial", "28000", "🍳"), ("Mie Ayam", "22000", "🍜"), ("Es Teh Manis", "6000", "🧊")):
            catalog.create_product(db, owner, {"name": n, "price": p, "unit": "porsi", "emoji": e})
        _user(db, owner, "Ani Kasir", "cashier", [db.scalar(text("select id from branches"))], username="kasir1")
        db.commit()
    return cid


def seed(business: str = "all", days: int = 30, suffix: str = "") -> dict[str, uuid.UUID | None]:
    """Returns {business: company id, or None when it already existed}."""
    if settings.production:
        raise DemoRefused("seed-demo never runs in production (APP_ENV=production).")
    if not 1 <= days <= MAX_DAYS:
        raise ValueError(f"--days must be 1..{MAX_DAYS}")
    out: dict[str, uuid.UUID | None] = {}
    if business in ("all", "kopi"):
        out["kopi"] = seed_kopi(days, CODES["kopi"] + suffix)
    if business in ("all", "optik"):
        out["optik"] = seed_optik(days, CODES["optik"] + suffix)
    if business == "all":
        out["trial"] = seed_trial(CODES["trial"] + suffix)
    ensure_admin()
    return out


def logins(suffix: str = "") -> list[tuple[str, str, str]]:
    """What to type to try each demo (shown by the CLI and the docs)."""
    k, o, t = (CODES[x] + suffix for x in ("kopi", "optik", "trial"))
    kk, oo, tt = (c.replace("-", "") for c in (k, o, t))
    return [
        ("Admin platform", ADMIN_EMAIL, PASSWORD),
        ("Kopi Demo · pemilik", f"owner@{kk}.test", PASSWORD),
        ("Kopi Demo · manajer", f"manager@{kk}.test", PASSWORD),
        ("Kopi Demo · manajer (PIN, setujui diskon)", f"kode {k} · manajer1", PIN),
        ("Kopi Demo · kasir (PIN)", f"kode {k} · kasir1", PIN),
        ("Kopi Demo · barista (PIN)", f"kode {k} · barista1", PIN),
        ("Optik Demo · pemilik", f"owner@{oo}.test", PASSWORD),
        ("Optik Demo · kasir (PIN)", f"kode {o} · kasir1", PIN),
        ("Warung Coba (trial) · pemilik", f"owner@{tt}.test", PASSWORD),
    ]
