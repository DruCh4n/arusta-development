"""Products, categories, product photos, the cashier menu and company settings."""
import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from sqlalchemy import func, select

from ..actor import Invalid
from ..models import Product
from ..services import branches, catalog, companies, stock
from ..tax import compute, label
from ..web import Ctx, form_dict, redirect, render, user_ctx

router = APIRouter()


# ── Products ──────────────────────────────────────────────────────────────
@router.get("/products")
def product_list(q: str = "", category: str = "", ctx: Ctx = Depends(user_ctx)):
    cat_id = None
    if category:
        try:
            cat_id = uuid.UUID(category)
        except ValueError:
            cat_id = None
    rows = catalog.products(ctx.db, ctx.actor, q=q, category_id=cat_id)
    cats = catalog.categories(ctx.db, ctx.actor)
    with_recipe = {p.id for p in rows if p.recipe}  # recipe lines are loaded in one extra query (selectin)
    total = ctx.db.scalar(select(func.count()).select_from(Product))
    return render(ctx, "products/index.html", products=rows, categories=cats, cat_names={c.id: c.name for c in cats},
                  q=q, category=category, with_recipe=with_recipe, total=total, variant_counts=catalog.variant_counts(ctx.db))


def _form(ctx: Ctx, product, values: dict, errors: dict, status_code: int = 200, vvalues: dict | None = None):
    pid = product.id if product else None
    model, vrows = None, []
    if product is not None and product.variant_of:
        model = ctx.db.get(Product, product.variant_of)
    elif product is not None:
        vs = catalog.variants(ctx.db, product.id)
        mine = [b.id for b in branches.visible(ctx.db, ctx.actor)]
        onhand = stock.onhand_by_product(ctx.db, [v.id for v in vs], mine)
        vrows = [(v, onhand.get(v.id, Decimal(0))) for v in vs]
    comps = catalog.component_choices(ctx.db, exclude=pid)
    recipe_rows = [{"component_id": c, "quantity": q} for c, q in zip(values.get("component_ids") or [], values.get("quantities") or [])]
    data = {"components": [{"id": str(c.id), "name": c.name, "unit": c.unit} for c in comps], "rows": recipe_rows}
    rows = catalog.branch_rows(ctx.db, ctx.actor, product) if product else []
    return render(ctx, "products/form.html", status_code=status_code, product=product, values=values, errors=errors,
                  categories=catalog.categories(ctx.db, ctx.actor), units=catalog.UNITS, recipe_data=data, branch_rows=rows,
                  model=model, variant_rows=vrows, is_model=bool(vrows), vvalues=vvalues or {},
                  vlabel=catalog.variant_label)


def _values(p) -> dict:
    return {"name": p.name, "sku": p.sku or "", "category_id": str(p.category_id) if p.category_id else "", "price": p.price,
            "unit": p.unit, "tracks_stock": p.tracks_stock, "min_stock": f"{p.min_stock.normalize():f}", "emoji": p.emoji or "",
            "active": p.active, "component_ids": [str(r.component_id) for r in p.recipe],
            "quantities": [f"{r.quantity.normalize():f}" for r in p.recipe],
            "variant_color": p.variant_color or "", "variant_size": p.variant_size or "",
            "repurchase_days": p.repurchase_days or "", "commission_type": p.commission_type or "",
            "commission_value": ("" if p.commission_value is None else
                                 (int(p.commission_value) if p.commission_type == "fixed" else f"{p.commission_value.normalize():f}"))}


def _posted(f: dict) -> dict:
    for k in ("active", "tracks_stock", "remove_image"):
        f[k] = k in f
    for k in ("component_ids", "quantities"):
        v = f.get(k) or []
        f[k] = [v] if isinstance(v, str) else v
    return f


@router.get("/products/new")
def product_new(ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require(*catalog.MANAGERS)
    return _form(ctx, None, {"unit": "pcs", "active": True, "price": "", "component_ids": [], "quantities": []}, {})


@router.post("/products/new")
async def product_create(request: Request, ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require(*catalog.MANAGERS)
    f = _posted(await form_dict(request))
    try:
        p = catalog.create_product(ctx.db, ctx.actor, f)
    except Invalid as e:
        f.pop("image_data", None)
        return _form(ctx, None, f, e.errors, 422)
    ctx.db.commit()
    return redirect(ctx, f"/products/{p.id}", ctx.t("common.saved"))


@router.get("/products/categories")
def category_list(ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require(*catalog.MANAGERS)
    counts = dict(ctx.db.execute(select(Product.category_id, func.count()).group_by(Product.category_id)).all())
    return render(ctx, "products/categories.html", categories=catalog.categories(ctx.db, ctx.actor), counts=counts,
                  errors={}, values={}, edit_id=None)


@router.post("/products/categories")
async def category_save(request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    f["active"] = "active" in f or not f.get("id")
    cid = uuid.UUID(f["id"]) if f.get("id") else None
    try:
        catalog.save_category(ctx.db, ctx.actor, cid, f)
    except Invalid as e:
        counts = dict(ctx.db.execute(select(Product.category_id, func.count()).group_by(Product.category_id)).all())
        return render(ctx, "products/categories.html", status_code=422, categories=catalog.categories(ctx.db, ctx.actor),
                      counts=counts, errors=e.errors, values=f, edit_id=cid)
    ctx.db.commit()
    return redirect(ctx, "/products/categories", ctx.t("common.saved"))


@router.get("/products/{product_id}")
def product_edit(product_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    p = catalog.get_product(ctx.db, ctx.actor, product_id)
    return _form(ctx, p, _values(p), {})


@router.post("/products/{product_id}")
async def product_update(product_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = _posted(await form_dict(request))
    try:
        catalog.update_product(ctx.db, ctx.actor, product_id, f)
    except Invalid as e:
        f.pop("image_data", None)
        return _form(ctx, catalog.get_product(ctx.db, ctx.actor, product_id), f, e.errors, 422)
    ctx.db.commit()
    return redirect(ctx, f"/products/{product_id}", ctx.t("common.saved"))


@router.post("/products/{product_id}/variants")
async def product_variants(product_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        made = catalog.add_variants(ctx.db, ctx.actor, product_id, f)
    except Invalid as e:
        p = catalog.get_product(ctx.db, ctx.actor, product_id)
        return _form(ctx, p, _values(p), {"v_" + k: v for k, v in e.errors.items()}, 422, vvalues=f)
    ctx.db.commit()
    return redirect(ctx, f"/products/{product_id}#variants", ctx.t("product.variants_made", n=made))


@router.post("/products/{product_id}/branches")
async def product_branches(product_id: uuid.UUID, request: Request, ctx: Ctx = Depends(user_ctx)):
    f = await form_dict(request)
    try:
        catalog.save_branch_settings(ctx.db, ctx.actor, product_id, f)
    except Invalid as e:
        p = catalog.get_product(ctx.db, ctx.actor, product_id)
        return _form(ctx, p, _values(p), e.errors, 422)
    ctx.db.commit()
    return redirect(ctx, f"/products/{product_id}#branches", ctx.t("common.saved"))


@router.get("/products/{product_id}/image")
def product_image(product_id: uuid.UUID, ctx: Ctx = Depends(user_ctx)):
    img = catalog.image(ctx.db, ctx.actor, product_id)
    # The URL carries ?v=<version>, so a new photo gets a new URL: cache it for a year.
    return Response(img.data, media_type=img.content_type,
                    headers={"Cache-Control": "private, max-age=31536000, immutable", "ETag": f'"{product_id}-{img.version}"'})


# ── Menu (read-only price list for cashiers) ──────────────────────────────
@router.get("/menu")
def menu_page(branch: str = "", ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require("owner", "manager", "cashier")
    mine = branches.visible(ctx.db, ctx.actor, active_only=True)
    chosen = next((b for b in mine if str(b.id) == branch), mine[0] if mine else None)
    items = catalog.menu(ctx.db, ctx.actor, chosen.id) if chosen else []
    used = {i.category_id for i in items}
    cats = [c for c in catalog.categories(ctx.db, ctx.actor, active_only=True) if c.id in used]
    c = ctx.company
    tax_note = None
    if c.tax_mode != "none":
        tax_note = ctx.t(f"menu.tax_{c.tax_mode}", tax=label(c.tax_name, c.tax_rate))
    return render(ctx, "menu.html", branches=mine, branch=chosen, items=items, categories=cats, tax_note=tax_note)


# ── Settings (owner) ──────────────────────────────────────────────────────
def _settings_values(c) -> dict:
    v = {k: getattr(c, k) for k in companies.SETTINGS_FIELDS}
    v["tax_rate"] = f"{Decimal(v['tax_rate']).normalize():f}" if v["tax_rate"] is not None else ""  # 10.00 -> 10
    return v


def _tax_example(values: dict):
    try:
        r = compute(25000, values.get("tax_mode") or "none", Decimal(str(values.get("tax_rate") or 0).replace(",", ".")))
    except Exception:  # noqa: BLE001 - only a preview
        return None
    return r if r.tax else None


@router.get("/settings")
def settings_page(ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require("owner")
    v = _settings_values(ctx.company)
    return render(ctx, "settings.html", values=v, errors={}, example=_tax_example(v))


@router.post("/settings")
async def settings_save(request: Request, ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require("owner")
    f = await form_dict(request)
    f["feature_optical"] = "feature_optical" in f
    try:
        companies.update_settings(ctx.db, ctx.actor, f)
    except Invalid as e:
        return render(ctx, "settings.html", status_code=422, values=f, errors=e.errors, example=None)
    ctx.db.commit()
    return redirect(ctx, "/settings", ctx.t("common.saved"))


@router.post("/settings/qris")
async def settings_qris(request: Request, ctx: Ctx = Depends(user_ctx)):
    ctx.actor.require("owner")
    f = await form_dict(request)
    try:
        companies.set_qris(ctx.db, ctx.actor, f.get("qris_data"), remove=bool(f.get("remove")))
    except Invalid as e:
        v = _settings_values(ctx.company)
        return render(ctx, "settings.html", status_code=422, values=v, errors=e.errors, example=_tax_example(v))
    ctx.db.commit()
    return redirect(ctx, "/settings", ctx.t("common.saved"))
