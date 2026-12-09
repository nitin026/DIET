"""The portion solver: pure numbers, checked by hand."""

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from backend.services.portions import MealInput, PortionError, solve_portions

LIMITS = {"scale_min": 0.5, "scale_max": 2.0, "tolerance": 0.10}
SHARES = [0.25, 0.10, 0.30, 0.10, 0.25]


def day(energies, proteins, *, energy=2000, protein=60, caps=None, **limits):
    meals = [
        MealInput(e, p, (caps or [float("inf")] * 5)[i])
        for i, (e, p) in enumerate(zip(energies, proteins, strict=True))
    ]
    targets = [energy * s for s in SHARES]
    return solve_portions(meals, targets, protein, **(LIMITS | limits))


def test_dishes_already_at_target_are_served_whole():
    result = day([500, 200, 600, 200, 500], [10, 4, 12, 4, 10], protein=40)
    assert result.scales == pytest.approx((1.0,) * 5)
    assert result.protein_met and all(result.energy_within_tolerance)


def test_a_small_dish_is_scaled_up_to_its_share():
    # 300 kcal serving, 450 kcal wanted at breakfast-sized slot: 1.5x, by hand.
    result = day([300, 200, 600, 200, 500], [8, 4, 12, 4, 10], energy=1800, protein=0)
    assert result.scales[0] == pytest.approx(1.5)
    assert result.energy_kcal == pytest.approx(
        sum(s * e for s, e in zip(result.scales, [300, 200, 600, 200, 500], strict=True))
    )


def test_scales_never_leave_half_to_double():
    result = day([100, 100, 100, 100, 100], [2] * 5, energy=2400, protein=0)
    assert all(0.5 <= s <= 2.0 for s in result.scales)
    assert not any(result.energy_within_tolerance)  # 100 kcal cannot reach 600 kcal


def test_a_dish_too_big_for_its_slot_is_flagged_not_hidden():
    result = day([2000, 200, 600, 200, 500], [30, 4, 12, 4, 10], protein=0)
    assert result.scales[0] == pytest.approx(0.5)
    assert result.energy_within_tolerance == (False, True, True, True, True)


def test_protein_target_is_reached_when_the_energy_limits_allow():
    # At exact portions protein is 28 g; energy may rise 10% per meal, which gives up to 30.8 g.
    result = day([500, 200, 600, 200, 500], [6, 2, 8, 2, 10], protein=30)
    assert result.protein_met and result.protein_g >= 30 - 1e-9
    assert all(result.energy_within_tolerance)


def test_protein_that_cannot_be_reached_is_reported_and_energy_is_kept():
    result = day([500, 200, 600, 200, 500], [1, 1, 1, 1, 1], protein=60)
    assert not result.protein_met
    assert all(result.energy_within_tolerance)
    assert result.scales == pytest.approx((1.0,) * 5, abs=0.06)


def test_sodium_style_ceiling_is_respected():
    caps = [float("inf"), float("inf"), 0.9, float("inf"), float("inf")]
    result = day([500, 200, 800, 200, 500], [10, 4, 12, 4, 10], caps=caps, protein=0)
    assert result.scales[2] <= 0.9 + 1e-9


def test_portions_are_in_five_percent_steps_when_that_is_safe():
    result = day([512, 213, 577, 188, 469], [11, 4, 12, 4, 9], protein=0)
    assert all(round(s / 0.05) * 0.05 == pytest.approx(s) for s in result.scales)


def test_rounding_never_drops_protein_below_target():
    result = day([512, 213, 577, 188, 469], [11, 4, 12, 4, 9], protein=40)
    assert result.protein_met == (result.protein_g >= 40 - 1e-9)
    if result.protein_met:
        assert result.protein_g >= 40 - 1e-9


@pytest.mark.parametrize(
    ("energies", "proteins", "caps", "targets"),
    [
        ([0, 1, 1, 1, 1], [1] * 5, None, [1] * 5),
        ([-5, 1, 1, 1, 1], [1] * 5, None, [1] * 5),
        ([1] * 5, [-1, 1, 1, 1, 1], None, [1] * 5),
        ([1] * 5, [1] * 5, [0.4, 9, 9, 9, 9], [1] * 5),
        ([1] * 5, [1] * 5, None, [0, 1, 1, 1, 1]),
        ([1] * 5, [1] * 5, None, [1] * 4),
    ],
    ids=[
        "zero-energy",
        "negative-energy",
        "negative-protein",
        "ceiling-below-min",
        "zero-target",
        "count",
    ],
)
def test_bad_inputs_raise(energies, proteins, caps, targets):
    meals = [
        MealInput(e, p, (caps or [9.0] * 5)[i])
        for i, (e, p) in enumerate(zip(energies, proteins, strict=True))
    ]
    with pytest.raises(PortionError):
        solve_portions(meals, targets, 10, **LIMITS)


@settings(max_examples=150, deadline=None)
@given(
    energies=st.lists(st.floats(80, 1500), min_size=5, max_size=5),
    proteins=st.lists(st.floats(0, 60), min_size=5, max_size=5),
    energy=st.floats(1200, 3500),
    protein=st.floats(0, 150),
)
def test_every_result_respects_the_limits(energies, proteins, energy, protein):
    result = day(energies, proteins, energy=energy, protein=protein)
    assert all(0.5 - 1e-9 <= s <= 2.0 + 1e-9 for s in result.scales)
    targets = [energy * s for s in SHARES]
    for s, e, t, within in zip(
        result.scales, energies, targets, result.energy_within_tolerance, strict=True
    ):
        if within:
            assert abs(s * e - t) <= 0.10 * t + 1e-6
    assert result.protein_met == (result.protein_g >= protein - 1e-9)
