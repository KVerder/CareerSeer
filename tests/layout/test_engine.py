from __future__ import annotations

import math
import os
import time

import numpy as np
import pytest

from careerseer.layout import LayoutEdge, LayoutNode, LayoutParams, compute_layout, relax_local
from careerseer.layout.engine import _collision_pass, _repulsion_barnes_hut


def _params(**kwargs: object) -> LayoutParams:
    values: dict[str, object] = {"iterations": 140, "local_iterations": 80}
    values.update(kwargs)
    return LayoutParams.model_validate(values)


def test_compute_layout_is_order_independent_and_rounded() -> None:
    nodes = [LayoutNode("a", 10, "one"), LayoutNode("b", 12, "one"), LayoutNode("c", 8, "two")]
    edges = [LayoutEdge("a", "b", 0.8), LayoutEdge("b", "c", 0.4)]
    first = compute_layout(nodes, edges, prior={}, pins={}, params=_params(), seed=17)
    second = compute_layout(
        list(reversed(nodes)), list(reversed(edges)), prior={}, pins={}, params=_params(), seed=17
    )
    assert first == second
    assert all(len(str(value).split(".")[-1]) <= 2 for point in first.values() for value in point)


def test_pins_never_move_and_anchors_are_bounded() -> None:
    nodes = [LayoutNode("a", 12, "one"), LayoutNode("b", 12, "one"), LayoutNode("c", 12, "one")]
    edges = [LayoutEdge("a", "b", 1.0), LayoutEdge("b", "c", 0.2)]
    prior = {"a": (0.0, 0.0), "b": (50.0, 0.0)}
    pins = {"c": (100.0, 0.0)}
    result = compute_layout(nodes, edges, prior=prior, pins=pins, params=_params(), seed=4)
    assert result["c"] == pins["c"]
    assert math.dist(result["a"], prior["a"]) <= 8.0
    assert math.dist(result["b"], prior["b"]) <= 8.0


def test_stronger_spring_shortens_its_pair() -> None:
    nodes = [LayoutNode("a", 6), LayoutNode("b", 6)]
    params = _params(iterations=260, kc=0, kg=0, q0=100)
    weak = compute_layout(
        nodes, [LayoutEdge("a", "b", 0.1)], prior={}, pins={}, params=params, seed=2
    )
    strong = compute_layout(
        nodes, [LayoutEdge("a", "b", 0.9)], prior={}, pins={}, params=params, seed=2
    )
    assert math.dist(strong["a"], strong["b"]) < math.dist(weak["a"], weak["b"])


def test_two_cliques_keep_the_weak_bridge_longer_than_their_strong_links() -> None:
    nodes = [LayoutNode(str(index), 5, "left" if index < 4 else "right") for index in range(8)]
    edges = [
        LayoutEdge(str(first), str(second), 0.8)
        for group in (range(4), range(4, 8))
        for first in group
        for second in group
        if first < second
    ]
    edges.append(LayoutEdge("3", "4", 0.1))
    positions = compute_layout(nodes, edges, prior={}, pins={}, params=LayoutParams(), seed=5)
    strongest = max(
        math.dist(positions[edge.a], positions[edge.b]) for edge in edges if edge.strength == 0.8
    )
    bridge = math.dist(positions["3"], positions["4"])
    assert strongest < bridge


def test_barbell_bridge_node_lands_between_the_two_bells() -> None:
    nodes = [
        LayoutNode(str(index), 5, "left" if index < 4 else "right" if index < 8 else "bridge")
        for index in range(9)
    ]
    edges = [
        LayoutEdge(str(first), str(second), 0.8)
        for group in (range(4), range(4, 8))
        for first in group
        for second in group
        if first < second
    ]
    edges.extend((LayoutEdge("3", "8", 0.8), LayoutEdge("8", "4", 0.8)))
    positions = compute_layout(nodes, edges, prior={}, pins={}, params=LayoutParams(), seed=5)
    bridge = positions["8"]
    endpoint_distance = math.dist(positions["3"], positions["4"])
    assert math.dist(bridge, positions["3"]) < endpoint_distance
    assert math.dist(bridge, positions["4"]) < endpoint_distance


def test_local_relaxation_moves_only_endpoints_and_one_hop_neighbours() -> None:
    nodes = [LayoutNode(node_id, 8, "g") for node_id in "abcdef"]
    edges = [
        LayoutEdge("a", "b", 0.4),
        LayoutEdge("b", "c", 0.4),
        LayoutEdge("d", "e", 0.4),
    ]
    positions = {
        "a": (0.0, 0.0),
        "b": (40.0, 0.0),
        "c": (80.0, 0.0),
        "d": (300.0, 0.0),
        "e": (340.0, 0.0),
        "f": (700.0, 0.0),
    }
    pins = {"c": positions["c"]}
    result = relax_local(
        nodes,
        edges,
        positions=positions,
        pins=pins,
        changed=[("a", "b")],
        params=_params(),
        seed=11,
    )
    assert result["c"] == positions["c"]
    assert result["d"] == positions["d"]
    assert result["e"] == positions["e"]
    assert result["f"] == positions["f"]
    assert result["a"] != positions["a"] or result["b"] != positions["b"]


def test_hard_collision_pass_separates_overlapping_nodes() -> None:
    nodes = [LayoutNode("a", 14), LayoutNode("b", 14)]
    result = compute_layout(
        nodes,
        [],
        prior={"a": (0.0, 0.0), "b": (1.0, 0.0)},
        pins={},
        params=_params(iterations=2, q0=1, kg=0, kc=0, max_anchor_shift=100),
        seed=3,
    )
    assert math.dist(result["a"], result["b"]) >= 32.0 - 0.05


def test_collision_pass_resolves_multiple_coincident_nodes() -> None:
    positions = np.zeros((7, 2))
    radii = np.full(7, 10.0)
    inverse_mass = np.ones(7)
    _collision_pass(positions, radii, inverse_mass, 4.0)
    for first in range(7):
        for second in range(first + 1, 7):
            assert math.dist(positions[first], positions[second]) >= 24.0 - 1e-6


def test_collision_pass_preserves_anchor_bound() -> None:
    positions = np.zeros((2, 2))
    radii = np.full(2, 10.0)
    inverse_mass = np.array([1.0 / 20.0, 1.0])
    anchor = np.zeros(2)
    _collision_pass(
        positions,
        radii,
        inverse_mass,
        4.0,
        anchor_points={0: anchor},
        max_anchor_shift=8.0,
    )
    assert math.dist(positions[0], anchor) <= 8.0
    assert math.dist(positions[0], positions[1]) >= 24.0 - 1e-6


def test_collision_pass_rejects_overlapping_immutable_pins() -> None:
    positions = np.zeros((2, 2))
    radii = np.full(2, 10.0)
    inverse_mass = np.zeros(2)
    with pytest.raises(ValueError, match="pinned nodes overlap"):
        _collision_pass(
            positions,
            radii,
            inverse_mass,
            4.0,
            fixed_points={0: np.zeros(2), 1: np.zeros(2)},
        )


def test_zero_radius_nodes_have_finite_barnes_hut_forces() -> None:
    positions = np.column_stack((np.arange(1501, dtype=float), np.zeros(1501)))
    charges = np.zeros(1501)
    force = _repulsion_barnes_hut(positions, charges, 0.9)
    assert np.isfinite(force).all()


def test_pin_overrides_prior_anchor_for_same_node() -> None:
    result = compute_layout(
        [LayoutNode("pinned", 10)],
        [],
        prior={"pinned": (100.0, 100.0)},
        pins={"pinned": (0.0, 0.0)},
        params=_params(iterations=1),
        seed=2,
    )
    assert result["pinned"] == (0.0, 0.0)


def test_input_errors_are_clear() -> None:
    with pytest.raises(ValueError, match="unique"):
        compute_layout(
            [LayoutNode("a", 5), LayoutNode("a", 6)],
            [],
            prior={},
            pins={},
            params=_params(),
            seed=0,
        )
    with pytest.raises(ValueError, match="unknown node"):
        compute_layout(
            [LayoutNode("a", 5)],
            [LayoutEdge("a", "b", 0.5)],
            prior={},
            pins={},
            params=_params(),
            seed=0,
        )


@pytest.mark.slow
@pytest.mark.skipif(
    os.getenv("CAREERSEER_RUN_LAYOUT_BENCHMARK") != "1", reason="explicit benchmark run"
)
def test_layout_2500_nodes_25000_edges_under_twenty_seconds() -> None:
    nodes = [
        LayoutNode(f"p-{index:04d}", 5 + index % 8, f"c-{index % 20}") for index in range(2500)
    ]
    edges = [
        LayoutEdge(
            nodes[index].id,
            nodes[(index + offset) % len(nodes)].id,
            0.2 + 0.8 * ((index + offset) % 7) / 7,
        )
        for index in range(len(nodes))
        for offset in range(1, 11)
    ]
    started = time.perf_counter()
    result = compute_layout(nodes, edges, prior={}, pins={}, params=LayoutParams(), seed=5)
    elapsed = time.perf_counter() - started
    assert len(result) == 2500
    assert elapsed < 20.0
