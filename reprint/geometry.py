"""第二版相对固定纸面的装向几何。

纸面按印张号登记后不动；``N`` 为正装，第二版坐标与纸面一基行列坐标一致；
``S`` 为从正装平面旋转半周（180°），格 ``(r, c)`` 落到
``(rows + 1 - r, columns + 1 - c)``。
"""
from collections.abc import Iterable

from paper.grid import Cell, GridShape

MARK_NORMAL = 'N'
MARK_HALF_TURN = 'S'
MARKS = (MARK_NORMAL, MARK_HALF_TURN)


def normalize_cells(cells: Iterable[Iterable[int]]) -> tuple[Cell, ...]:
    return tuple(sorted((int(row), int(column)) for row, column in cells))


def rotate_half_turn(cells: Iterable[Iterable[int]], shape: GridShape) -> tuple[Cell, ...]:
    rows, columns = shape.rows, shape.columns
    return tuple(sorted((rows + 1 - row, columns + 1 - column)
                        for row, column in normalize_cells(cells)))


def second_layer_cells(designed: Iterable[Iterable[int]], shape: GridShape,
                       mark: str) -> tuple[Cell, ...]:
    """给定第二版设计格与装向标，返回落在纸面上的第二层格集合。"""
    designed = normalize_cells(designed)
    if mark == MARK_NORMAL:
        return designed
    if mark == MARK_HALF_TURN:
        return rotate_half_turn(designed, shape)
    raise ValueError(f'装向标只能是 {MARK_NORMAL} 或 {MARK_HALF_TURN}。')


def coverage_matches_order(actual: Iterable[Iterable[int]],
                          designed: Iterable[Iterable[int]]) -> bool:
    """实际覆盖与工单第二版的固定格范围逐格相符（集合相等）。"""
    return {tuple(cell) for cell in normalize_cells(actual)} == \
        {tuple(cell) for cell in normalize_cells(designed)}


def orientations_equivalent(designed: Iterable[Iterable[int]],
                            shape: GridShape) -> bool:
    """两种装向所得覆盖是否相同（等效则均可用）。"""
    normal = second_layer_cells(designed, shape, MARK_NORMAL)
    turned = second_layer_cells(designed, shape, MARK_HALF_TURN)
    return set(normal) == set(turned)
