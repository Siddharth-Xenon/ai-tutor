"""Seam 3: Concept key normalization."""

import pytest

from app.services.learning.concepts import concept_key


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("Backpropagation", "backpropagation"),
        ("  gradient   descent \n", "gradient descent"),
        ("Gradient\tDescent", "gradient descent"),
        ("\uff32\uff2e\uff2e", "rnn"),  # full-width letters fold under NFKC
        ("ﬁne-tuning", "fine-tuning"),  # the "fi" ligature folds under NFKC
        ("backprop", "backprop"),  # different words stay different
    ],
)
def test_concept_key_folds_case_width_and_spacing(name: str, key: str) -> None:
    assert concept_key(name) == key
