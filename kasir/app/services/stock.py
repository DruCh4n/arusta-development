"""The stock ledger. Every stock change is a row in stock_movements; a DB trigger keeps stock_balances.

The app login cannot write balances, so there is no way to "just set" a stock number.
"""
import uuid
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..actor import Actor
from ..models import Product, RecipeItem, StockBalance, StockMovement


def usage(db: Session, items: list[tuple[uuid.UUID, Decimal]]) -> dict[uuid.UUID, Decimal]:
    """What selling these (product, qty) pairs uses up: the product itself if it tracks stock,
    otherwise its recipe components. Products with neither use nothing. Two queries."""
    ids = {pid for pid, _ in items}
    products = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(ids)))} if ids else {}
    recipes: dict[uuid.UUID, list[RecipeItem]] = defaultdict(list)
    if ids:
        for r in db.scalars(select(RecipeItem).where(RecipeItem.product_id.in_(ids))):
            recipes[r.product_id].append(r)
    out: dict[uuid.UUID, Decimal] = defaultdict(Decimal)
    for pid, qty in items:
        p = products.get(pid)
        if p is None:
            continue
        if p.tracks_stock:
            out[pid] += qty
        for r in recipes.get(pid, []):
            out[r.component_id] += qty * r.quantity
    return dict(out)


def post(db: Session, actor: Actor | None, company_id: uuid.UUID, branch_id: uuid.UUID,
         changes: dict[uuid.UUID, Decimal], kind: str, ref_type: str, ref_id: uuid.UUID | None, note: str = "") -> None:
    """Write ledger rows (+ in, - out). Zero changes are skipped."""
    who = actor.id if actor and not actor.is_admin else None
    for pid, qty in sorted(changes.items()):
        if qty:
            db.add(StockMovement(company_id=company_id, branch_id=branch_id, product_id=pid, quantity=qty, kind=kind,
                                 ref_type=ref_type, ref_id=ref_id, note=note, created_by=who))
    db.flush()


def balances(db: Session, branch_id: uuid.UUID) -> dict[uuid.UUID, Decimal]:
    return {b.product_id: b.quantity for b in db.scalars(select(StockBalance).where(StockBalance.branch_id == branch_id))}


def onhand_total(db: Session, product_id: uuid.UUID) -> Decimal:
    """On hand across every branch of the company."""
    return db.scalar(select(func.coalesce(func.sum(StockBalance.quantity), 0)).where(StockBalance.product_id == product_id))


def onhand_by_product(db: Session, product_ids: list[uuid.UUID], branch_ids: list[uuid.UUID]) -> dict[uuid.UUID, Decimal]:
    """On hand per product, summed over the given branches. One query."""
    if not product_ids or not branch_ids:
        return {}
    return dict(db.execute(select(StockBalance.product_id, func.sum(StockBalance.quantity))
                           .where(StockBalance.product_id.in_(product_ids), StockBalance.branch_id.in_(branch_ids))
                           .group_by(StockBalance.product_id)).all())


def low_stock(db: Session, branch_id: uuid.UUID) -> set[uuid.UUID]:
    """Products to flag as low in a branch: stock items at/below their minimum, and recipe products
    that use such an item. Three queries."""
    bal = balances(db, branch_id)
    tracked = list(db.scalars(select(Product).where(Product.tracks_stock, Product.active)))
    low = {p.id for p in tracked if bal.get(p.id, Decimal(0)) <= p.min_stock}
    if low:
        low |= set(db.scalars(select(RecipeItem.product_id).where(RecipeItem.component_id.in_(low))))
    return low
