"""IFCT 2017 values read by eye from the rendered pages (PDF page numbers below)."""

import pytest

from backend.services.food_db import load_food_db


@pytest.mark.parametrize(
    ("code", "nutrient", "expected"),
    [
        ("A015", "energy_kj", 1491.0),  # raw milled rice, Table 1, PDF page 41
        ("A007", "vitamin_c_mg", 4.26),  # tender local maize, Table 2, PDF page 71
        ("M001", "retinol_ug", 198.0),  # whole raw egg, Table 3, PDF page 117
        ("A010", "magnesium_mg", 146.0),  # ragi, Table 5, PDF page 152
        ("N003", "sodium_mg", 36.70),  # chicken breast, Table 5, PDF page 186
    ],
)
def test_known_ifct_value(code, nutrient, expected):
    assert load_food_db().food(code).nutrients[nutrient] == expected


def test_boiled_rice_worked_by_hand():
    # 60 g of A015: 1491 kJ and 7.94 g protein per 100 g; 1 kcal = 4.18 kJ; yield 2.8
    result = load_food_db().nutrition("plain-boiled-rice")
    assert result.per_serving["energy_kj"].amount == pytest.approx(894.6)
    assert result.per_serving["energy_kcal"].amount == pytest.approx(894.6 / 4.18, abs=1e-3)
    assert result.per_serving["protein_g"].amount == pytest.approx(4.764)
    assert result.cooked_weight_g == pytest.approx(168.0)
    assert result.per_100g_cooked["energy_kj"].amount == pytest.approx(532.5)
    assert result.yield_verified is False
