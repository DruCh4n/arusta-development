"""Catalog: categories, products, photos, recipes/bundles and per-branch availability + price.

Owners and managers manage the catalog. A manager may change availability/price only for their own
branches. Cashiers read the menu (prices as sold in a branch).
"""
import base64
import re
import uuid
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..actor import Actor, Invalid, NotFound
from ..models import Branch, BranchProduct, Category, Product, ProductImage, RecipeItem
from . import audit
from .common import flush_unique

UNITS = ("pcs", "cup", "porsi", "botol", "bungkus", "lembar", "kg", "gram", "liter", "ml", "pasang", "set")
MAX_IMAGE = 300 * 1024
SKU_RE = re.compile(r"^[A-Za-z0-9._/-]{1,40}$")
PRODUCT_FIELDS = ("name", "sku", "category_id", "price", "unit", "tracks_stock", "min_stock", "emoji", "active", "repurchase_days",
                  "commission_type", "commission_value")
VARIANT_FIELDS = ("variant_of", "variant_color", "variant_size")
MANAGERS = ("owner", "manager")


# ── Parsing helpers ───────────────────────────────────────────────────────
def parse_rupiah(v, key: str, errors: dict, required: bool = True) -> int | None:
    """'12.500', '12500', 'Rp 12.500' → 12500. Whole Rupiah only."""
    s = re.sub(r"[^0-9]", "", str(v or ""))
    if not s:
        if required:
            errors[key] = "err.required"
        return None
    n = int(s)
    if n > 1_000_000_000:
        errors[key] = "err.range"
    return n


def parse_qty(v, key: str, errors: dict) -> Decimal | None:
    s = str(v or "").strip().replace(",", ".")
    if not s:
        errors[key] = "err.required"
        return None
    try:
        d = Decimal(s)
    except InvalidOperation:
        errors[key] = "err.number"
        return None
    if d <= 0 or d > Decimal("1000000") or d != d.quantize(Decimal("0.001")):
        errors[key] = "err.qty"
    return d


# ── Categories ────────────────────────────────────────────────────────────
def categories(db: Session, actor: Actor, active_only: bool = False) -> list[Category]:
    q = select(Category).order_by(Category.sort_order, Category.name)
    if active_only:
        q = q.where(Category.active)
    return list(db.scalars(q))


def save_category(db: Session, actor: Actor, category_id: uuid.UUID | None, data: dict) -> Category:
    actor.require(*MANAGERS)
    name = (data.get("name") or "").strip()
    errors: dict[str, str] = {}
    if not 1 <= len(name) <= 60:
        errors["name"] = "err.name_len60"
    try:
        order = int(data.get("sort_order") or 0)
    except ValueError:
        order, errors["sort_order"] = 0, "err.number"
    if errors:
        raise Invalid(errors)
    fields = ("name", "sort_order", "active")
    if category_id is None:
        c = Category(company_id=actor.company_id, name=name, sort_order=order, active=bool(data.get("active", True)))
        flush_unique(db, c, {"name": "err.category_taken"})
        audit.record(db, actor, "create", "category", c.id, after=audit.snapshot(c, fields))
        return c
    c = db.get(Category, category_id)
    if c is None:
        raise NotFound()
    before = audit.snapshot(c, fields)
    c.name, c.sort_order, c.active = name, order, bool(data.get("active", True))
    flush_unique(db, None, {"name": "err.category_taken"})
    if audit.snapshot(c, fields) != before:
        audit.record(db, actor, "update", "category", c.id, before=before, after=audit.snapshot(c, fields))
    return c


# ── Products ──────────────────────────────────────────────────────────────
def products(db: Session, actor: Actor, q: str = "", category_id: uuid.UUID | None = None,
             include_inactive: bool = True) -> list[Product]:
    actor.require(*MANAGERS)
    stmt = select(Product).where(Product.variant_of.is_(None)).order_by(Product.name)
    if q:
        like = f"%{q.strip()}%"
        hits = select(Product.variant_of).where(Product.variant_of.is_not(None), Product.name.ilike(like) | Product.sku.ilike(like))
        stmt = stmt.where(Product.name.ilike(like) | Product.sku.ilike(like) | Product.id.in_(hits))
    if category_id:
        stmt = stmt.where(Product.category_id == category_id)
    if not include_inactive:
        stmt = stmt.where(Product.active)
    return list(db.scalars(stmt))


def get_product(db: Session, actor: Actor, product_id: uuid.UUID) -> Product:
    actor.require(*MANAGERS)
    p = db.get(Product, product_id)
    if p is None:
        raise NotFound()
    return p


def component_choices(db: Session, exclude: uuid.UUID | None = None) -> list[Product]:
    """Products that can go into a recipe: stock-tracked items that have no recipe themselves (one level only)."""
    has_recipe = select(RecipeItem.product_id).distinct()
    q = select(Product).where(Product.tracks_stock, Product.id.not_in(has_recipe)).order_by(Product.name)
    if exclude:
        q = q.where(Product.id != exclude)
    return list(db.scalars(q))


def _image(data_url: str | None, errors: dict) -> tuple[str, bytes] | None:
    """A data: URL from the browser (already resized to 640 px). Checked by its magic bytes."""
    if not data_url:
        return None
    m = re.match(r"^data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=]+)$", data_url.strip())
    if not m:
        errors["image"] = "err.image"
        return None
    try:
        raw = base64.b64decode(m.group(2), validate=True)
    except ValueError:
        errors["image"] = "err.image"
        return None
    kind = ("image/jpeg" if raw[:3] == b"\xff\xd8\xff" else "image/png" if raw[:8] == b"\x89PNG\r\n\x1a\n"
            else "image/webp" if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP" else None)
    if kind is None:
        errors["image"] = "err.image"
        return None
    if len(raw) > MAX_IMAGE:
        errors["image"] = "err.image_size"
        return None
    return kind, raw


def _clean_product(db: Session, data: dict, product_id: uuid.UUID | None) -> dict:
    errors: dict[str, str] = {}
    name = (data.get("name") or "").strip()
    if not 1 <= len(name) <= 80:
        errors["name"] = "err.name_len80"
    sku = (data.get("sku") or "").strip() or None
    if sku and not SKU_RE.match(sku):
        errors["sku"] = "err.sku"
    category_id = None
    if data.get("category_id"):
        try:
            category_id = uuid.UUID(data["category_id"])
        except ValueError:
            errors["category_id"] = "err.category"
        else:
            if db.get(Category, category_id) is None:  # RLS: only this company's categories exist
                errors["category_id"] = "err.category"
    price = parse_rupiah(data.get("price"), "price", errors)
    unit = data.get("unit") or "pcs"
    if unit not in UNITS:
        errors["unit"] = "err.unit"
    tracks = bool(data.get("tracks_stock"))
    min_stock = Decimal("0")
    if tracks and str(data.get("min_stock") or "").strip():
        try:
            min_stock = Decimal(str(data["min_stock"]).replace(",", "."))
            if min_stock < 0:
                errors["min_stock"] = "err.range"
        except InvalidOperation:
            errors["min_stock"] = "err.number"
    emoji = (data.get("emoji") or "").strip() or None
    if emoji and len(emoji) > 16:
        errors["emoji"] = "err.emoji"
    # Optical shops: remind the customer to buy again after this many days per unit (e.g. monthly contact lenses).
    repurchase = None
    raw = str(data.get("repurchase_days") or "").strip()
    if raw:
        if not raw.isdigit() or not 1 <= int(raw) <= 365:
            errors["repurchase_days"] = "err.repurchase_days"
        else:
            repurchase = int(raw)

    # Recipe lines: component_ids[] + quantities[]
    comps, qtys = data.get("component_ids") or [], data.get("quantities") or []
    if isinstance(comps, str):
        comps = [comps]
    if isinstance(qtys, str):
        qtys = [qtys]
    allowed = {p.id: p for p in component_choices(db, exclude=product_id)}
    recipe: dict[uuid.UUID, Decimal] = {}
    for i, (c, qv) in enumerate(zip(comps, qtys)):
        if not c and not str(qv).strip():
            continue
        try:
            cid = uuid.UUID(c)
        except ValueError:
            errors["recipe"] = "err.recipe_component"
            continue
        if cid not in allowed:
            errors["recipe"] = "err.recipe_component"
            continue
        q = parse_qty(qv, f"recipe_{i}", errors)
        if f"recipe_{i}" in errors:
            errors["recipe"] = errors.pop(f"recipe_{i}")
            continue
        if cid in recipe:
            errors["recipe"] = "err.recipe_duplicate"
        recipe[cid] = q  # type: ignore[assignment]
    if product_id and is_model(db, product_id):
        tracks, min_stock = False, Decimal("0")  # a model has no stock of its own: each variant has
        if recipe:
            errors["recipe"] = "err.model_recipe"
    if recipe and tracks:
        errors["tracks_stock"] = "err.recipe_and_stock"
    if recipe and product_id and db.scalar(select(func.count()).select_from(RecipeItem).where(RecipeItem.component_id == product_id)):
        errors["recipe"] = "err.recipe_nested"  # this product is itself a component somewhere
    if product_id and not tracks and db.scalar(select(func.count()).select_from(RecipeItem).where(RecipeItem.component_id == product_id)):
        errors["tracks_stock"] = "err.component_needs_stock"
    image = _image(data.get("image_data"), errors)
    ctype, cvalue = clean_commission(data, errors)
    if errors:
        raise Invalid(errors)
    return {"name": name, "sku": sku, "category_id": category_id, "price": price, "unit": unit, "tracks_stock": tracks,
            "min_stock": min_stock, "emoji": emoji, "active": bool(data.get("active", True)), "recipe": recipe,
            "repurchase_days": repurchase, "commission_type": ctype, "commission_value": cvalue,
            "image": image, "remove_image": bool(data.get("remove_image"))}


COMMISSION_TYPES = ("percent", "fixed")


def clean_commission(data: dict, errors: dict) -> tuple[str | None, Decimal | None]:
    """Staff commission on a product: none, a percent of the line total (0.01–100), or fixed Rupiah per unit."""
    ctype = str(data.get("commission_type") or "").strip() or None
    raw = str(data.get("commission_value") or "").strip()
    if ctype is None:
        return None, None
    if ctype not in COMMISSION_TYPES:
        errors["commission_type"] = "err.commission"
        return None, None
    if ctype == "fixed":
        v = parse_rupiah(raw, "commission_value", errors)
        if v is not None and not 1 <= v <= 1_000_000_000:
            errors["commission_value"] = "err.commission"
        return ctype, (Decimal(v) if v else None)
    try:
        v = Decimal(raw.replace(",", ".").replace("%", ""))
        if not v.is_finite() or not Decimal("0.01") <= v <= 100 or v != v.quantize(Decimal("0.01")):
            raise InvalidOperation
    except InvalidOperation:
        errors["commission_value"] = "err.commission_pct"
        return ctype, None
    return ctype, v


def commission_for(p: Product, quantity: Decimal, line_total: int) -> int:
    """What the cashier earns on one sale line, in whole Rupiah (half up)."""
    if not p.commission_type or not p.commission_value:
        return 0
    if p.commission_type == "percent":
        amount = Decimal(line_total) * p.commission_value / 100
    else:
        amount = p.commission_value * quantity
    return int(amount.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _snap(p: Product) -> dict:
    d = audit.snapshot(p, PRODUCT_FIELDS + (VARIANT_FIELDS if p.variant_of else ()))
    d["recipe"] = {str(r.component_id): str(r.quantity.normalize()) for r in p.recipe}
    d["image_version"] = p.image_version
    return d


def _apply(db: Session, p: Product, c: dict) -> None:
    for k in PRODUCT_FIELDS:
        setattr(p, k, c[k])
    p.updated_at = func.now()
    current = {r.component_id: r for r in p.recipe}
    for cid, r in current.items():
        if cid not in c["recipe"]:
            p.recipe.remove(r)
        else:
            r.quantity = c["recipe"][cid]
    for cid, q in c["recipe"].items():
        if cid not in current:
            p.recipe.append(RecipeItem(company_id=p.company_id, component_id=cid, quantity=q))


def _apply_image(db: Session, p: Product, c: dict) -> None:
    img = db.get(ProductImage, p.id)
    if c["image"]:
        kind, raw = c["image"]
        p.image_version += 1
        if img is None:
            db.add(ProductImage(company_id=p.company_id, product_id=p.id, content_type=kind, data=raw, version=p.image_version))
        else:
            img.content_type, img.data, img.version = kind, raw, p.image_version
    elif c["remove_image"] and img is not None:
        db.delete(img)
        p.image_version = 0


def create_product(db: Session, actor: Actor, data: dict) -> Product:
    actor.require(*MANAGERS)
    c = _clean_product(db, data, None)
    p = Product(company_id=actor.company_id, recipe=[])
    _apply(db, p, c)
    flush_unique(db, p, {"sku": "err.sku_taken"})
    _apply_image(db, p, c)
    db.flush()
    db.refresh(p)
    audit.record(db, actor, "create", "product", p.id, after=_snap(p))
    return p


def update_product(db: Session, actor: Actor, product_id: uuid.UUID, data: dict) -> Product:
    p = get_product(db, actor, product_id)
    if p.variant_of is not None:
        return update_variant(db, actor, p, data)
    before = _snap(p)
    c = _clean_product(db, data, p.id)
    _apply(db, p, c)
    flush_unique(db, None, {"sku": "err.sku_taken"})
    _apply_image(db, p, c)
    _sync_variants(db, p)
    db.flush()
    db.refresh(p)
    after = _snap(p)
    if after != before:
        audit.record(db, actor, "update", "product", p.id, before=before, after=after)
    return p


# ── Variants (a model with one product per colour/size, each with its own stock) ──
def variant_label(color: str | None, size: str | None) -> str:
    return " ".join(x for x in (color, size) if x)


def variant_name(model_name: str, color: str | None, size: str | None) -> str:
    return f"{model_name} · {variant_label(color, size)}"


def is_model(db: Session, product_id: uuid.UUID) -> bool:
    return db.scalar(select(func.count()).select_from(Product).where(Product.variant_of == product_id)) > 0


def variants(db: Session, model_id: uuid.UUID) -> list[Product]:
    return list(db.scalars(select(Product).where(Product.variant_of == model_id)
                           .order_by(func.lower(func.coalesce(Product.variant_color, "")), Product.variant_size)))


def variant_counts(db: Session) -> dict[uuid.UUID, int]:
    return dict(db.execute(select(Product.variant_of, func.count()).where(Product.variant_of.is_not(None))
                           .group_by(Product.variant_of)).all())


def _sync_variants(db: Session, model: Product) -> None:
    """Variants share the model's name, category, unit, emoji and rebuy reminder."""
    for v in variants(db, model.id):
        v.name = variant_name(model.name, v.variant_color, v.variant_size)
        v.category_id, v.unit, v.emoji = model.category_id, model.unit, model.emoji
        v.repurchase_days = model.repurchase_days
        v.commission_type, v.commission_value = model.commission_type, model.commission_value


def _split(v, limit: int, key: str, errors: dict) -> list[str]:
    out: list[str] = []
    for part in str(v or "").replace(";", ",").split(","):
        part = " ".join(part.split())
        if not part:
            continue
        if len(part) > limit:
            errors[key] = "err.too_long"
        elif part.lower() not in {x.lower() for x in out}:
            out.append(part)
    return out


def _sku_part(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", s).upper()[:8]


def add_variants(db: Session, actor: Actor, model_id: uuid.UUID, data: dict) -> int:
    """Make one variant for every colour × size that does not exist yet. Returns how many were made.

    data: colors ("Hitam, Coklat"), sizes ("50, 52"), price (default: the model's), sku_prefix, min_stock.
    The first variants turn the product into a model: it stops tracking stock (each variant tracks its own)."""
    m = get_product(db, actor, model_id)
    errors: dict[str, str] = {}
    if m.variant_of is not None:
        raise Invalid({"colors": "err.variant_of_variant"})
    colors = _split(data.get("colors"), 30, "colors", errors)
    sizes = _split(data.get("sizes"), 20, "sizes", errors)
    if not colors and not sizes:
        errors.setdefault("colors", "err.variant_empty")
    if len(colors or [None]) * len(sizes or [None]) > 100:
        errors["colors"] = "err.variant_many"
    price = parse_rupiah(data.get("price"), "price", errors, required=False)
    if price is None:
        price = m.price
    prefix = str(data.get("sku_prefix") or "").strip()
    if prefix and not re.fullmatch(r"[A-Za-z0-9._/-]{1,20}", prefix):
        errors["sku_prefix"] = "err.sku"
    min_stock = Decimal("0")
    if str(data.get("min_stock") or "").strip():
        try:
            min_stock = Decimal(str(data["min_stock"]).replace(",", "."))
            if min_stock < 0:
                raise InvalidOperation
        except InvalidOperation:
            errors["min_stock"] = "err.number"
    first = not is_model(db, m.id)
    if first:
        if m.recipe:
            errors["colors"] = "err.model_recipe"
        elif db.scalar(select(func.count()).select_from(RecipeItem).where(RecipeItem.component_id == m.id)):
            errors["colors"] = "err.model_component"
        elif m.tracks_stock:
            from .stock import onhand_total  # local import: stock imports catalog
            if onhand_total(db, m.id) != 0:
                errors["colors"] = "err.model_has_stock"
    if errors:
        raise Invalid(errors)
    if first and m.tracks_stock:
        before = _snap(m)
        m.tracks_stock, m.min_stock = False, Decimal("0")
        db.flush()
        audit.record(db, actor, "update", "product", m.id, before=before, after=_snap(m))
    existing = {(str(v.variant_color or "").lower(), str(v.variant_size or "").lower()) for v in variants(db, m.id)}
    made = 0
    for color in colors or [None]:
        for size in sizes or [None]:
            if (str(color or "").lower(), str(size or "").lower()) in existing:
                continue
            sku = "-".join(x for x in (prefix, _sku_part(color or ""), _sku_part(size or "")) if x)[:40] if prefix else None
            v = Product(company_id=m.company_id, variant_of=m.id, variant_color=color, variant_size=size,
                        name=variant_name(m.name, color, size), sku=sku, category_id=m.category_id, price=price,
                        unit=m.unit, tracks_stock=True, min_stock=min_stock, emoji=m.emoji, active=True, recipe=[],
                        repurchase_days=m.repurchase_days, commission_type=m.commission_type,
                        commission_value=m.commission_value)
            flush_unique(db, v, {"sku_prefix": "err.sku_taken"})
            audit.record(db, actor, "create", "product", v.id, after=_snap(v))
            made += 1
    return made


def update_variant(db: Session, actor: Actor, v: Product, data: dict) -> Product:
    """Colour, size, SKU, price, minimum stock and on/off of one variant. Name, category, unit come from the model."""
    m = db.get(Product, v.variant_of)
    errors: dict[str, str] = {}
    color = " ".join(str(data.get("variant_color") or "").split()) or None
    size = " ".join(str(data.get("variant_size") or "").split()) or None
    if color and len(color) > 30:
        errors["variant_color"] = "err.too_long"
    if size and len(size) > 20:
        errors["variant_size"] = "err.too_long"
    if not color and not size:
        errors["variant_color"] = "err.variant_empty"
    taken = db.scalar(select(func.count()).select_from(Product).where(
        Product.variant_of == m.id, Product.id != v.id,
        func.lower(func.coalesce(Product.variant_color, "")) == (color or "").lower(),
        func.lower(func.coalesce(Product.variant_size, "")) == (size or "").lower()))
    if taken:
        errors["variant_color"] = "err.variant_taken"
    sku = (data.get("sku") or "").strip() or None
    if sku and not SKU_RE.match(sku):
        errors["sku"] = "err.sku"
    price = parse_rupiah(data.get("price"), "price", errors)
    tracks = bool(data.get("tracks_stock"))
    min_stock = Decimal("0")
    if tracks and str(data.get("min_stock") or "").strip():
        try:
            min_stock = Decimal(str(data["min_stock"]).replace(",", "."))
            if min_stock < 0:
                raise InvalidOperation
        except InvalidOperation:
            errors["min_stock"] = "err.number"
    if not tracks and db.scalar(select(func.count()).select_from(RecipeItem).where(RecipeItem.component_id == v.id)):
        errors["tracks_stock"] = "err.component_needs_stock"
    if errors:
        raise Invalid(errors)
    before = _snap(v)
    v.variant_color, v.variant_size, v.sku, v.price = color, size, sku, price
    v.tracks_stock, v.min_stock, v.active = tracks, min_stock, bool(data.get("active", True))
    v.name = variant_name(m.name, color, size)
    v.category_id, v.unit, v.emoji = m.category_id, m.unit, m.emoji
    v.updated_at = func.now()
    flush_unique(db, None, {"sku": "err.sku_taken"})
    db.refresh(v)
    after = _snap(v)
    if after != before:
        audit.record(db, actor, "update", "product", v.id, before=before, after=after)
    return v


def image(db: Session, actor: Actor, product_id: uuid.UUID) -> ProductImage:
    """Any signed-in user of the company may see product photos (the POS and menu need them)."""
    img = db.get(ProductImage, product_id)
    if img is None:
        raise NotFound()
    return img


# ── Per-branch availability and price ─────────────────────────────────────
def branch_rows(db: Session, actor: Actor, product: Product) -> list[tuple[Branch, BranchProduct | None, bool]]:
    """Every branch with its override (if any) and whether the actor may change it."""
    rows = {bp.branch_id: bp for bp in db.scalars(select(BranchProduct).where(BranchProduct.product_id == product.id))}
    out = []
    for b in db.scalars(select(Branch).order_by(Branch.name)):
        if actor.can_branch(b.id):
            out.append((b, rows.get(b.id), True))
    return out


def save_branch_settings(db: Session, actor: Actor, product_id: uuid.UUID, data: dict) -> None:
    """data: avail_<branch_id> = on, price_<branch_id> = '' or Rupiah. Only branches the actor manages."""
    p = get_product(db, actor, product_id)
    existing = {bp.branch_id: bp for bp in db.scalars(select(BranchProduct).where(BranchProduct.product_id == p.id))}
    errors: dict[str, str] = {}
    changes: list[dict] = []
    for b in db.scalars(select(Branch)):
        if not actor.can_branch(b.id) or f"seen_{b.id}" not in data:
            continue
        avail = f"avail_{b.id}" in data
        price = parse_rupiah(data.get(f"price_{b.id}"), f"price_{b.id}", errors, required=False)
        bp = existing.get(b.id)
        before = {"available": bp.available, "price_override": bp.price_override} if bp else {"available": True, "price_override": None}
        after = {"available": avail, "price_override": price}
        if before == after:
            continue
        if avail and price is None:
            if bp is not None:
                db.delete(bp)  # back to the default: available at the normal price
        elif bp is None:
            db.add(BranchProduct(company_id=p.company_id, branch_id=b.id, product_id=p.id, available=avail, price_override=price))
        else:
            bp.available, bp.price_override = avail, price
        changes.append({"branch": b.code, "before": before, "after": after})
    if errors:
        raise Invalid(errors)
    db.flush()
    if changes:
        audit.record(db, actor, "branch_prices", "product", p.id, before={c["branch"]: c["before"] for c in changes},
                     after={c["branch"]: c["after"] for c in changes})


# ── Menu (what a branch sells, at the branch price) ───────────────────────
@dataclass
class MenuItem:
    id: uuid.UUID
    name: str
    category_id: uuid.UUID | None
    price: int
    base_price: int
    unit: str
    emoji: str | None
    image_version: int
    sku: str | None
    image_id: uuid.UUID | None = None     # whose photo to show (a variant without one shows its model's)
    model_id: uuid.UUID | None = None     # set on variants: the till groups them under one tile
    model_name: str = ""
    variant: str = ""


def menu(db: Session, actor: Actor, branch_id: uuid.UUID) -> list[MenuItem]:
    """Active products available in a branch with the price actually charged there. Constant query count, no N+1.

    Ingredients (used in a recipe and priced Rp 0, e.g. coffee beans) are not sold on their own, so they are left out.
    A model with variants is not sold itself; its variants are, while the model is active and available too."""
    actor.require_branch(branch_id)
    overrides = {bp.product_id: bp for bp in db.scalars(select(BranchProduct).where(BranchProduct.branch_id == branch_id))}
    ingredients = select(RecipeItem.component_id).distinct()
    model_ids = set(db.scalars(select(Product.variant_of).where(Product.variant_of.is_not(None)).distinct()))
    rows = list(db.scalars(select(Product).where(Product.active, ~((Product.price == 0) & Product.id.in_(ingredients)))
                           .order_by(Product.name)))

    def sold_here(p: Product) -> bool:
        bp = overrides.get(p.id)
        return bp is None or bp.available

    models = {p.id: p for p in rows if p.id in model_ids and sold_here(p)}
    out = []
    for p in rows:
        if p.id in model_ids or not sold_here(p):
            continue
        m = models.get(p.variant_of) if p.variant_of else None
        if p.variant_of and m is None:
            continue
        bp = overrides.get(p.id)
        price = bp.price_override if bp is not None and bp.price_override is not None else p.price
        img_id, img_v = (p.id, p.image_version) if p.image_version or m is None else (m.id, m.image_version)
        out.append(MenuItem(p.id, p.name, p.category_id, price, p.price, p.unit, p.emoji, img_v, p.sku, img_id,
                            m.id if m else None, m.name if m else "",
                            variant_label(p.variant_color, p.variant_size) if m else ""))
    return out


def price_in_branch(db: Session, product: Product, branch_id: uuid.UUID) -> int | None:
    """The price charged in a branch, or None if not sold there (inactive or unavailable)."""
    if not product.active:
        return None
    bp = db.get(BranchProduct, (branch_id, product.id))
    if bp is not None and not bp.available:
        return None
    return bp.price_override if bp is not None and bp.price_override is not None else product.price
