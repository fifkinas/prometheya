"""The server writes a sum the way every screen does («Ж-1d», 03.10.2026).

Pure, no database: the bytes are the contract. The frontend twin is pinned by
`Frontend/src/lib/money.test.ts` with the same values.
"""

from decimal import Decimal

import pytest

from core.money import hryvnia, rate_pair

NBSP = "\u00a0"


@pytest.mark.parametrize(
    ("amount", "text"),
    [
        (Decimal("0"), f"0{NBSP}₴"),
        (Decimal("45"), f"45{NBSP}₴"),
        (Decimal("37.5"), f"37,50{NBSP}₴"),
        (Decimal("1500"), f"1{NBSP}500{NBSP}₴"),
        (Decimal("12480.00"), f"12{NBSP}480{NBSP}₴"),
        (Decimal("1583200"), f"1{NBSP}583{NBSP}200{NBSP}₴"),
        (Decimal("0.07"), f"0,07{NBSP}₴"),
        (Decimal("-37.50"), f"\u221237,50{NBSP}₴"),
    ],
)
def test_a_sum_reads_like_the_screens(amount, text):
    assert hryvnia(amount) == text


def test_an_int_and_a_float_from_the_edge_read_the_same():
    assert hryvnia(4320) == f"4{NBSP}320{NBSP}₴"
    # 0.1 + 0.2 is 0.30000000000000004 as a float; a person writes 0,30.
    assert hryvnia(0.1 + 0.2) == f"0,30{NBSP}₴"


def test_half_a_kopeck_rounds_up_as_the_payroll_does():
    assert hryvnia(Decimal("2.675")) == f"2,68{NBSP}₴"


def test_the_rate_pair_shares_one_sign():
    assert rate_pair(Decimal("180"), Decimal("150")) == f"180{NBSP}/{NBSP}150{NBSP}₴/год"
    assert rate_pair(Decimal("5.35"), 4) == f"5,35{NBSP}/{NBSP}4{NBSP}₴/год"
