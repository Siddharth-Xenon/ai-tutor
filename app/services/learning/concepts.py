"""Concept key normalization (pure)."""

import unicodedata


def concept_key(name: str) -> str:
    """The key a Concept is stored under: NFKC, lowercase, trimmed, whitespace
    collapsed.

    Only case, width and spacing are folded. "backprop" and "backpropagation"
    stay separate Concepts; the Tutor reuses an existing name to join them.
    """
    return " ".join(unicodedata.normalize("NFKC", name).lower().split())


def display_name(name: str) -> str:
    """The spelling shown for a new Concept: the first one seen, tidied."""
    return " ".join(unicodedata.normalize("NFKC", name).split())
