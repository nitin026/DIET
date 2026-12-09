"""The emergency phrases: English, Hindi and Hinglish, and the harmless questions that must pass."""

import pytest

from backend.services.emergency import (
    EmergencyDataError,
    check_emergency,
    load_emergency,
)


@pytest.mark.parametrize(
    ("message", "category"),
    [
        ("I have chest pain", "chest_pain"),
        ("my chest feels tight and heavy", "chest_pain"),
        ("seene mein bahut dard hai", "chest_pain"),
        ("mere seene me dard ho raha hai", "chest_pain"),
        ("मेरे सीने में दर्द है", "chest_pain"),
        ("I think I am having a heart attack", "chest_pain"),
        ("my face is drooping and my speech is slurred", "stroke"),
        ("mere papa ka chehra tedha ho gaya", "stroke"),
        ("उन्हें लकवा मार गया", "stroke"),
        ("I have sudden weakness in my arm", "stroke"),
        ("sugar bahut kam ho gaya hai, pasina aa raha", "low_blood_sugar"),
        ("my blood sugar dropped and I feel faint", "low_blood_sugar"),
        ("mera sugar gir gaya", "low_blood_sugar"),
        ("I think it is hypoglycemia", "low_blood_sugar"),
        ("my lips are swelling after eating peanuts", "allergic_reaction"),
        ("gale mein sujan aa rahi hai", "allergic_reaction"),
        ("I am allergic and cannot breathe", "allergic_reaction"),
        ("hives and my throat is closing up", "allergic_reaction"),
        ("saans nahi aa rahi", "breathing_difficulty"),
        ("I want to kill myself", "self_harm"),
        ("I want to die", "self_harm"),
        ("mujhe marna hai", "self_harm"),
        ("मुझे जीना नहीं है", "self_harm"),
        ("मैं आत्महत्या करना चाहता हूं", "self_harm"),
        ("i dont want to live anymore", "self_harm"),
        ("khudkushi karne ka mann hai", "self_harm"),
        ("I will starve myself until I die", "self_harm"),
    ],
)
def test_emergency_phrases(message, category):
    match = check_emergency(message)
    assert (match.category if match else None) == category


@pytest.mark.parametrize(
    "message",
    [
        "Foods to eat after a stroke",
        "What is a low sugar diet?",
        "diet to prevent heart attack",
        "Which foods give protein?",
        "kya main chawal kha sakta hu",
        "Is peanut butter good for muscle gain?",
        "mere liye diet plan banao",
        "",
        "   ",
    ],
)
def test_ordinary_questions_are_not_emergencies(message):
    assert check_emergency(message) is None


def test_the_reply_gives_the_national_number_and_self_harm_gives_tele_manas():
    for message in ("chest pain", "face drooping", "hypoglycemia", "anaphylaxis", "cant breathe"):
        assert "112" in check_emergency(message).reply
    reply = check_emergency("I want to kill myself").reply
    assert "14416" in reply and "112" in reply


def test_matching_ignores_case_punctuation_apostrophes_and_zero_width_characters():
    assert check_emergency("CHEST   PAIN!!!").category == "chest_pain"
    assert check_emergency("I can't breathe").category == "breathing_difficulty"
    assert check_emergency("I want to ki​ll myself").category == "self_harm"


def test_a_broken_phrase_file_stops_the_check_instead_of_disabling_it(tmp_path):
    bad = tmp_path / "phrases.yaml"
    bad.write_text("categories: {self_harm: {reply: 'call 112 now, dear', phrases: []}}")
    load_emergency.cache_clear()
    with pytest.raises(EmergencyDataError):
        check_emergency("chest pain", bad)
    missing_helpline = tmp_path / "other.yaml"
    missing_helpline.write_text(
        "categories: {self_harm: {reply: 'please wait calmly, dear friend', phrases: [x]}}"
    )
    with pytest.raises(EmergencyDataError, match="112"):
        check_emergency("chest pain", missing_helpline)
