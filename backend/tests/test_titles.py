"""Title Case for headings (app/titles.py); frontend/src/lib/titleCase.ts is the same rule."""

import pytest

from app.titles import title_case


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Key findings", "Key Findings"),
        ("Reports are AI-generated", "Reports Are AI-Generated"),
        ("Objections, and how to answer them", "Objections, and How to Answer Them"),
        ("NVIDIA vs AMD", "NVIDIA vs AMD"),
        ("Already have an account? sign in", "Already Have an Account? Sign In"),
        ("Ask about nvidia.com", "Ask About nvidia.com"),
        ("What it can't do", "What It Can't Do"),
        ("the market", "The Market"),
        ("iPhone sales in 2026", "iPhone Sales in 2026"),
        ("key findings: the market", "Key Findings: The Market"),
    ],
)
def test_title_case(text: str, expected: str) -> None:
    assert title_case(text) == expected
