"""Energy for the ICMR reference man and woman, copied by hand from the guideline.

Source: ICMR-NIN "Nutrient Requirements for Indians: RDA and EAR, 2020",
Table 4.23 "Energy requirements of Indians at different ages", printed page 68
(PDF page 83). The table's footnote a says values are rounded to the nearest 10 kcal/d.

    Men,   65 kg: sedentary 2110, moderate 2710, heavy 3470
    Women, 55 kg: sedentary 1660, moderate 2130, heavy 2720
    Pregnant: + 350      Lactating: + 600 (0-6 months), + 520 (7-12 months)

Table 4.23 prints no age on the adult rows; 25 years is the test profile's age.
Height does not enter the energy calculation; it is chosen to give a normal BMI.
"""

import pytest

from tests.targets_helpers import payload, targets, woman


@pytest.mark.parametrize(
    ("activity", "kcal"),
    [("sedentary", 2110), ("moderate", 2710), ("heavy", 3470)],
)
def test_reference_man_energy(activity, kcal):
    # RDA 2020, Table 4.23, page 68: Men, 65.0 kg.
    result = targets(payload(activity=activity))
    assert result.energy.value == pytest.approx(kcal, rel=0.01)


@pytest.mark.parametrize(
    ("activity", "kcal"),
    [("sedentary", 1660), ("moderate", 2130), ("heavy", 2720)],
)
def test_reference_woman_energy(activity, kcal):
    # RDA 2020, Table 4.23, page 68: Women, 55.0 kg.
    result = targets(woman(activity=activity))
    assert result.energy.value == pytest.approx(kcal, rel=0.01)


def test_reference_woman_second_trimester():
    # RDA 2020, Table 4.23, page 68: sedentary 1660 + 350 (pregnant) = 2010.
    result = targets(woman(pregnancy_trimester=2))
    assert result.energy.value == pytest.approx(2010, rel=0.01)


def test_reference_woman_lactating_three_months():
    # RDA 2020, Table 4.23, page 68: sedentary 1660 + 600 (lactating 0-6 months) = 2260.
    result = targets(woman(lactation_months=3))
    assert result.energy.value == pytest.approx(2260, rel=0.01)
