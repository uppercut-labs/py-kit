"""Measurements on a grid of cells, shared by the picture checks."""

from __future__ import annotations

import numpy as np


def cell_means(a: np.ndarray, n: int) -> np.ndarray:
    """Mean of a (height, width) array over an n x n grid."""
    ys, xs = np.linspace(0, a.shape[0], n + 1).astype(int), np.linspace(0, a.shape[1], n + 1).astype(int)
    total = np.add.reduceat(np.add.reduceat(a, ys[:-1], axis=0), xs[:-1], axis=1)
    return total / np.outer(np.diff(ys), np.diff(xs))


def detail(a: np.ndarray) -> np.ndarray:
    """Gradient size per pixel."""
    down, across = np.gradient(a)
    return np.hypot(down, across)


def likeness(a: np.ndarray, b: np.ndarray) -> float:
    """Correlation of two detail maps: near 1 for the same picture, whatever its colour treatment."""
    a, b = a - a.mean(), b - b.mean()
    size_a, size_b = np.sqrt((a * a).sum()), np.sqrt((b * b).sum())
    if size_a < 1e-3 and size_b < 1e-3:
        return 1.0
    return float((a * b).sum() / (size_a * size_b + 1e-9))
