"""Aggregate the expanded run without new model calls."""

from .expanded_suite import cases
from .summarize_cross_domain import summarize


if __name__ == "__main__":
    summarize(catalog=cases())
