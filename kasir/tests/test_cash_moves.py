"""Cash in / out during a shift: changes the expected cash; limit for cashiers; never more than the drawer holds."""
import pytest

from app.actor import Invalid, NotFound
from app.services import companies, shifts
from tests.conftest import csrf, login_email, login_pin
from tests.test_pos import _cashier, _s, _sell, shop  # noqa: F401 - fixture
from tests.test_auth import _add_cashier


def _move(cid, actor, shift_id, kind, amount, reason="Beli es batu"):
    with _s(cid) as s:
        m = shifts.add_cash_move(s, actor, shift_id, {"kind": kind, "amount": amount, "reason": reason})
        s.commit()
        return m


def _sum(cid, owner, shift_id):
    with _s(cid) as s:
        return shifts.summary(s, shifts.get(s, owner, shift_id))


def test_cash_in_and_out_change_the_expected_cash(shop):
    a, owner, cashier, ids = shop
    cid, sid = a["id"], ids["shift"]
    _sell(cid, cashier, [{"product_id": str(ids["tea"]), "quantity": 2}])  # + 16.000 cash
    _move(cid, cashier, sid, "out", "Rp 20.000")
    _move(cid, cashier, sid, "in", "100.000", "Pemilik tambah uang kembalian")
    sm = _sum(cid, owner, sid)
    assert (sm.cash_in, sm.cash_out, sm.expected_cash) == (100000, 20000, 200000 + 16000 + 100000 - 20000)
    assert sm.total == 16000  # takings are sales only
    with _s(cid) as s:
        rows = shifts.cash_moves(s, sid)
        assert [(r.move.kind, r.move.amount, r.by) for r in rows] == [("out", 20000, "Kasir Satu"), ("in", 100000, "Kasir Satu")]
        sh = shifts.close_shift(s, cashier, sid, {"counted_cash": "296.000"})
        s.commit()
        assert sh.expected_cash == 296000
    with _s(cid) as s, pytest.raises(Invalid) as e:  # closed: no more moves
        shifts.add_cash_move(s, owner, sid, {"kind": "in", "amount": "1000", "reason": "Telat"})
    assert e.value.errors == {"amount": "err.shift_closed"}


def test_cash_move_rules(shop):
    a, owner, cashier, ids = shop
    cid, sid = a["id"], ids["shift"]
    with _s(cid) as s:
        for data, errs in [({"kind": "sideways", "amount": "1000", "reason": "Es"}, {"kind": "err.cash_kind", "reason": "err.reason"}),
                           ({"kind": "in", "amount": "0", "reason": "Es batu"}, {"amount": "err.cash_amount"}),
                           ({"kind": "in", "amount": "", "reason": "Es batu"}, {"amount": "err.required"}),
                           ({"kind": "out", "amount": "600.000", "reason": "Setor bank"}, {"amount": "err.cash_out_limit"}),
                           ({"kind": "out", "amount": "200.001", "reason": "Setor bank"}, {"amount": "err.cash_out_drawer"})]:
            with pytest.raises(Invalid) as e:
                shifts.add_cash_move(s, cashier, sid, data)
            assert e.value.errors == errs, data
            s.rollback()
    # an owner may take out more than the limit (as long as the drawer holds it)
    _move(cid, cashier, sid, "in", "500.000", "Modal tambahan")
    _move(cid, owner, sid, "out", "600.000", "Setor ke bank")
    # the owner can change the limit
    with _s(cid) as s:
        data = {"tax_mode": "none", "grace_minutes": "10", "cash_out_limit": "Rp 50.000"}
        companies.update_settings(s, owner, data)
        s.commit()
    with _s(cid) as s, pytest.raises(Invalid) as e:
        shifts.add_cash_move(s, cashier, sid, {"kind": "out", "amount": "60.000", "reason": "Beli gas"})
    assert e.value.errors == {"amount": "err.cash_out_limit"}
    # another cashier cannot touch this shift
    _add_cashier(cid, "kasir2", "654321")
    other = _cashier(cid, "kasir2")
    with _s(cid) as s, pytest.raises(NotFound):
        shifts.add_cash_move(s, other, sid, {"kind": "in", "amount": "1000", "reason": "Coba"})


def test_cash_pages(client, shop):
    a, owner, cashier, ids = shop
    sid = ids["shift"]
    login_pin(client, a["code"], "kasir1", "123456")
    r = client.get(f"/shifts/{sid}")
    assert r.status_code == 200 and f'action="/shifts/{sid}/cash"' in r.text
    h = {"csrf_token": csrf(client)}
    r = client.post(f"/shifts/{sid}/cash", data={**h, "kind": "out", "amount": "15000", "reason": "x"})
    assert r.status_code == 422 and 'id="cash_reason"' in r.text
    r = client.post(f"/shifts/{sid}/cash", data={**h, "kind": "out", "amount": "15000", "reason": "Beli es batu"},
                    follow_redirects=True)
    assert r.status_code == 200 and "Beli es batu" in r.text
    assert _sum(a["id"], owner, sid).cash_out == 15000
    client.cookies.clear()
    login_email(client, a["email"], "demo12345")
    r = client.get("/settings")
    assert 'name="cash_out_limit" value="500000"' in r.text
