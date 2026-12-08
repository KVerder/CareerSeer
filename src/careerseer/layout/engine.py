"""Pure, seeded spring layout and local relaxation (contract C3)."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol, cast

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from careerseer.rng import make_rng

type Point = tuple[float, float]


class _UniformRng(Protocol):
    def uniform(self, low: float, high: float) -> float: ...


@dataclass(frozen=True, slots=True)
class LayoutNode:
    """A posting represented in the network view."""

    id: str
    radius: float
    cluster_id: str | None = None


@dataclass(frozen=True, slots=True)
class LayoutEdge:
    """An undirected similarity spring between two postings."""

    a: str
    b: str
    strength: float


class LayoutParams(BaseModel):
    """Validated force-model parameters from network-view brief §5.3."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    k0: float = Field(default=0.08, gt=0)
    gamma: float = Field(default=1.5, gt=0)
    l_min: float = Field(default=30.0, ge=0)
    l_max: float = Field(default=160.0, gt=0)
    q0: float = Field(default=900.0, gt=0)
    theta: float = Field(default=0.9, gt=0)
    collision_pad: float = Field(default=4.0, ge=0)
    kc: float = Field(default=0.01, ge=0)
    kg: float = Field(default=0.005, ge=0)
    damping: float = Field(default=0.85, ge=0, le=1)
    iterations: int = Field(default=600, ge=1)
    local_iterations: int = Field(default=200, ge=1)
    anchor_mass: float = Field(default=20.0, gt=0)
    max_anchor_shift: float = Field(default=8.0, ge=0)

    @model_validator(mode="after")
    def validate_lengths(self) -> LayoutParams:
        """Require the spring rest-length interval to be ordered."""
        if self.l_min > self.l_max:
            raise ValueError("l_min must be less than or equal to l_max")
        return self


@dataclass(slots=True)
class _QuadNode:
    """One deterministic node in a Barnes-Hut quadtree."""

    x0: float
    y0: float
    size: float
    indices: np.ndarray
    children: tuple[int, ...]
    charge: float
    centre_x: float
    centre_y: float

    @property
    def leaf(self) -> bool:
        return not self.children


@dataclass(frozen=True, slots=True)
class _ForceModel:
    """Index arrays cached from the fixed graph topology."""

    first: np.ndarray
    second: np.ndarray
    stiffness: np.ndarray
    rest_length: np.ndarray
    clusters: tuple[np.ndarray, ...]


def _force_model(
    nodes: list[LayoutNode], edges: list[LayoutEdge], params: LayoutParams
) -> _ForceModel:
    """Prepare edge and cluster index arrays once per layout call."""
    index_by_id = {node.id: index for index, node in enumerate(nodes)}
    first = np.fromiter((index_by_id[edge.a] for edge in edges), dtype=np.int32)
    second = np.fromiter((index_by_id[edge.b] for edge in edges), dtype=np.int32)
    strength = np.fromiter((edge.strength for edge in edges), dtype=np.float64)
    stiffness = params.k0 * np.power(strength, params.gamma)
    rest_length = params.l_min + (params.l_max - params.l_min) * (1.0 - strength)
    cluster_indices: dict[str, list[int]] = defaultdict(list)
    for index, node in enumerate(nodes):
        if node.cluster_id is not None:
            cluster_indices[node.cluster_id].append(index)
    clusters = tuple(np.asarray(indices, dtype=np.int32) for indices in cluster_indices.values())
    return _ForceModel(first, second, stiffness, rest_length, clusters)


def _tree(positions: np.ndarray, charges: np.ndarray) -> list[_QuadNode]:
    """Build a square quadtree, inserting points in stable ID order."""
    low = positions.min(axis=0)
    high = positions.max(axis=0)
    side = max(float(np.max(high - low)), 1.0e-6)
    pad = side * 1.0e-9 + 1.0e-6
    x0 = float(low[0] - pad)
    y0 = float(low[1] - pad)
    side += 2.0 * pad
    result: list[_QuadNode] = []

    def build(indices: np.ndarray, left: float, bottom: float, width: float, depth: int) -> int:
        total = float(charges[indices].sum())
        if total > 0:
            centre = (positions[indices] * charges[indices, None]).sum(axis=0) / total
        else:
            centre = positions[indices].mean(axis=0)
        index = len(result)
        result.append(
            _QuadNode(left, bottom, width, indices, (), total, float(centre[0]), float(centre[1]))
        )
        if indices.size <= 32 or depth >= 32 or width <= 1.0e-8:
            return index

        half = width / 2.0
        points = positions[indices]
        quadrants = (points[:, 0] >= left + half).astype(np.int8) + 2 * (
            points[:, 1] >= bottom + half
        ).astype(np.int8)
        children: list[int] = []
        for quadrant in range(4):
            child_indices = indices[quadrants == quadrant]
            if child_indices.size == 0:
                continue
            child_left = left + (half if quadrant & 1 else 0.0)
            child_bottom = bottom + (half if quadrant & 2 else 0.0)
            children.append(build(child_indices, child_left, child_bottom, half, depth + 1))
        if children:
            result[index].children = tuple(children)
        return index

    build(np.arange(positions.shape[0], dtype=np.int32), x0, y0, side, 0)
    return result


def _repulsion_exact(positions: np.ndarray, charges: np.ndarray) -> np.ndarray:
    """Compute exact all-pairs inverse-square repulsion for small maps."""
    delta = positions[:, None, :] - positions[None, :, :]
    distance_sq = np.einsum("ijk,ijk->ij", delta, delta)
    np.fill_diagonal(distance_sq, np.inf)
    distance_sq = np.maximum(distance_sq, 1.0e-12)
    scale = (charges[:, None] * charges[None, :]) / (distance_sq * np.sqrt(distance_sq))
    return cast(np.ndarray, np.einsum("ij,ijk->ik", scale, delta))


def _repulsion_barnes_hut(positions: np.ndarray, charges: np.ndarray, theta: float) -> np.ndarray:
    """Compute approximate inverse-square repulsion using a deterministic quadtree."""
    tree = _tree(positions, charges)
    force = np.zeros_like(positions)
    count = positions.shape[0]
    node_count = len(tree)
    x0 = np.fromiter((node.x0 for node in tree), dtype=np.float64)
    y0 = np.fromiter((node.y0 for node in tree), dtype=np.float64)
    size = np.fromiter((node.size for node in tree), dtype=np.float64)
    centre_x = np.fromiter((node.centre_x for node in tree), dtype=np.float64)
    centre_y = np.fromiter((node.centre_y for node in tree), dtype=np.float64)
    node_charge = np.fromiter((node.charge for node in tree), dtype=np.float64)
    delta_x = positions[:, 0, None] - centre_x[None, :]
    delta_y = positions[:, 1, None] - centre_y[None, :]
    distance_sq = delta_x * delta_x + delta_y * delta_y
    contains = (
        (positions[:, 0, None] >= x0[None, :])
        & (positions[:, 0, None] <= (x0 + size)[None, :])
        & (positions[:, 1, None] >= y0[None, :])
        & (positions[:, 1, None] <= (y0 + size)[None, :])
    )
    can_accept = (
        ~contains
        & (distance_sq > 0)
        & (size[None, :] / np.sqrt(np.maximum(distance_sq, 1.0e-12)) < theta)
    )
    active = np.zeros((count, node_count), dtype=bool)
    accepted = np.zeros_like(active)
    active[:, 0] = True
    for node_index, node in enumerate(tree):
        if node.leaf:
            continue
        node_active = active[:, node_index]
        accepted[:, node_index] = node_active & can_accept[:, node_index]
        descend = node_active & ~can_accept[:, node_index]
        for child in node.children:
            active[:, child] = descend

    target_indices, node_indices = np.nonzero(accepted)
    if target_indices.size:
        dx = delta_x[target_indices, node_indices]
        dy = delta_y[target_indices, node_indices]
        dsq = distance_sq[target_indices, node_indices]
        scale = charges[target_indices] * node_charge[node_indices] / (dsq * np.sqrt(dsq))
        np.add.at(force[:, 0], target_indices, scale * dx)
        np.add.at(force[:, 1], target_indices, scale * dy)

    for node_index, node in enumerate(tree):
        if not node.leaf:
            continue
        targets = np.flatnonzero(active[:, node_index])
        if targets.size == 0:
            continue
        others = node.indices
        pair_delta = positions[targets, None, :] - positions[others][None, :, :]
        pair_distance_sq = np.einsum("ijk,ijk->ij", pair_delta, pair_delta)
        self_pair = targets[:, None] == others[None, :]
        pair_distance_sq[self_pair] = np.inf
        pair_distance_sq = np.maximum(pair_distance_sq, 1.0e-12)
        pair_scale = charges[targets, None] * charges[others][None, :]
        pair_scale /= pair_distance_sq * np.sqrt(pair_distance_sq)
        force[targets] += np.einsum("ij,ijk->ik", pair_scale, pair_delta)
    return force


def _validate_inputs(
    nodes: Sequence[LayoutNode], edges: Sequence[LayoutEdge], seed: int
) -> tuple[list[LayoutNode], list[LayoutEdge]]:
    ordered_nodes = sorted(nodes, key=lambda node: node.id)
    ids = [node.id for node in ordered_nodes]
    if any(not node_id for node_id in ids):
        raise ValueError("layout node IDs must be non-empty")
    if len(ids) != len(set(ids)):
        raise ValueError("layout node IDs must be unique")
    if seed < 0:
        raise ValueError("seed must be non-negative")
    for node in ordered_nodes:
        if not math.isfinite(node.radius) or node.radius < 0:
            raise ValueError(f"node {node.id!r} has an invalid radius")
    known = set(ids)
    ordered_edges = sorted(
        edges, key=lambda edge: (min(edge.a, edge.b), max(edge.a, edge.b), edge.strength)
    )
    seen: set[tuple[str, str]] = set()
    for edge in ordered_edges:
        key = (min(edge.a, edge.b), max(edge.a, edge.b))
        if edge.a not in known or edge.b not in known:
            raise ValueError(f"edge {edge.a!r}—{edge.b!r} refers to an unknown node")
        if edge.a == edge.b:
            raise ValueError("layout edges cannot connect a node to itself")
        if not math.isfinite(edge.strength) or not 0 < edge.strength <= 1:
            raise ValueError("edge strengths must be in (0, 1]")
        if key in seen:
            raise ValueError(f"duplicate layout edge {key!r}")
        seen.add(key)
    return ordered_nodes, ordered_edges


def _initial_positions(
    nodes: list[LayoutNode],
    edges: list[LayoutEdge],
    prior: Mapping[str, Point],
    pins: Mapping[str, Point],
    params: LayoutParams,
    rng: _UniformRng,
) -> np.ndarray:
    index_by_id = {node.id: index for index, node in enumerate(nodes)}
    positions = np.full((len(nodes), 2), np.nan, dtype=np.float64)
    for node_id, point in sorted(prior.items()):
        if node_id in index_by_id:
            positions[index_by_id[node_id]] = point
    for node_id, point in sorted(pins.items()):
        if node_id in index_by_id:
            positions[index_by_id[node_id]] = point

    neighbours: dict[str, list[tuple[float, str]]] = defaultdict(list)
    for edge in edges:
        neighbours[edge.a].append((edge.strength, edge.b))
        neighbours[edge.b].append((edge.strength, edge.a))
    cluster_members: dict[str, list[int]] = defaultdict(list)
    for index, node in enumerate(nodes):
        if node.cluster_id is not None:
            cluster_members[node.cluster_id].append(index)

    base_radius = max(params.l_min, 24.0)
    for index, node in enumerate(nodes):
        if np.isfinite(positions[index]).all():
            continue
        placed = [
            (strength, neighbour_id)
            for strength, neighbour_id in neighbours[node.id]
            if np.isfinite(positions[index_by_id[neighbour_id]]).all()
        ]
        if placed:
            strength, neighbour_id = sorted(placed, key=lambda item: (-item[0], item[1]))[0]
            del strength
            neighbour_index = index_by_id[neighbour_id]
            angle = float(rng.uniform(0.0, math.tau))
            distance = node.radius + nodes[neighbour_index].radius + params.collision_pad + 12.0
            positions[index] = positions[neighbour_index] + distance * np.array(
                [math.cos(angle), math.sin(angle)]
            )
            continue
        peers = [
            peer
            for peer in cluster_members.get(node.cluster_id or "", [])
            if peer != index and np.isfinite(positions[peer]).all()
        ]
        if peers:
            positions[index] = positions[peers].mean(axis=0)
            continue
        angle = float(rng.uniform(0.0, math.tau))
        ring = base_radius * (1.0 + math.sqrt(index + 1.0))
        positions[index] = (ring * math.cos(angle), ring * math.sin(angle))

    fixed_ids = set(prior) | set(pins)
    coincident: dict[Point, list[int]] = defaultdict(list)
    for index, position in enumerate(positions):
        if nodes[index].id not in fixed_ids:
            coincident[(float(position[0]), float(position[1]))].append(index)
    for members in coincident.values():
        if len(members) < 2:
            continue
        columns = math.ceil(math.sqrt(len(members)))
        rows = math.ceil(len(members) / columns)
        spacing = max(
            float(2.0 * max(nodes[index].radius for index in members) + params.collision_pad), 1.0
        )
        centre = positions[members].mean(axis=0)
        for rank, index in enumerate(members):
            row, column = divmod(rank, columns)
            positions[index] = centre + spacing * np.array(
                [column - (columns - 1) / 2.0, row - (rows - 1) / 2.0]
            )
    return positions


def _forces(
    positions: np.ndarray,
    model: _ForceModel,
    charges: np.ndarray,
    params: LayoutParams,
) -> np.ndarray:
    count = positions.shape[0]
    force = (
        _repulsion_exact(positions, charges)
        if count <= 1500
        else _repulsion_barnes_hut(positions, charges, params.theta)
    )
    if model.first.size:
        delta = positions[model.second] - positions[model.first]
        distance = np.maximum(np.linalg.norm(delta, axis=1), 1.0e-9)
        spring = (model.stiffness * (distance - model.rest_length) / distance)[:, None] * delta
        force[:, 0] += np.bincount(model.first, weights=spring[:, 0], minlength=count)
        force[:, 1] += np.bincount(model.first, weights=spring[:, 1], minlength=count)
        force[:, 0] -= np.bincount(model.second, weights=spring[:, 0], minlength=count)
        force[:, 1] -= np.bincount(model.second, weights=spring[:, 1], minlength=count)

    for members in model.clusters:
        centre = positions[members].mean(axis=0)
        force[members] -= params.kc * (positions[members] - centre)
    force -= params.kg * positions
    return force


def _collision_pass(
    positions: np.ndarray,
    radii: np.ndarray,
    inverse_mass: np.ndarray,
    pad: float,
    *,
    anchor_points: Mapping[int, np.ndarray] | None = None,
    fixed_points: Mapping[int, np.ndarray] | None = None,
    max_anchor_shift: float = 0.0,
) -> None:
    """Separate nodes in stable priority order while preserving pins and anchors."""
    if len(radii) < 2:
        return
    cell_size = max(float(2.0 * radii.max() + pad), 1.0)
    anchors = anchor_points or {}
    fixed = fixed_points or {}
    order = sorted(
        range(len(radii)),
        key=lambda index: (
            0 if index in fixed or inverse_mass[index] <= 0 else 1 if index in anchors else 2,
            index,
        ),
    )
    cells: dict[tuple[int, int], list[int]] = defaultdict(list)

    def collision_response(index: int, candidate: np.ndarray) -> tuple[bool, np.ndarray, float]:
        cell = (
            math.floor(float(candidate[0]) / cell_size),
            math.floor(float(candidate[1]) / cell_size),
        )
        nearby: list[int] = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                nearby.extend(cells.get((cell[0] + dx, cell[1] + dy), ()))
        if not nearby:
            return False, np.zeros(2), 0.0
        other_indices = np.asarray(nearby, dtype=np.int32)
        delta = candidate - positions[other_indices]
        distance = np.linalg.norm(delta, axis=1)
        minimum = radii[index] + radii[other_indices] + pad
        overlap = minimum - distance
        colliding = overlap > 1.0e-8
        if not colliding.any():
            return False, np.zeros(2), 0.0
        best = int(np.argmax(overlap))
        if distance[best] > 1.0e-12:
            direction = delta[best] / distance[best]
        else:
            other = int(other_indices[best])
            fraction = ((index + 1) * 73856093 ^ (other + 1) * 19349663) % 1_000_003
            angle = math.tau * fraction / 1_000_003
            direction = np.array([math.cos(angle), math.sin(angle)])
        return True, direction, float(overlap[best])

    for index in order:
        origin = fixed[index].copy() if index in fixed else positions[index].copy()
        anchor_origin = anchors.get(index)
        colliding, _, _ = collision_response(index, origin)
        if not colliding:
            positions[index] = origin
        else:
            if index in fixed or inverse_mass[index] <= 0:
                raise ValueError("pinned nodes overlap and cannot be separated")
            if anchor_origin is None:
                step = max(float(radii[index] + radii.max() + pad), 1.0)
                max_ring = 512
            else:
                step = max(max_anchor_shift / 4.0, 0.25)
                max_ring = int(max_anchor_shift / step) + 1
            found: np.ndarray | None = None
            for ring in range(1, max_ring + 1):
                offsets = [
                    *((x, -ring) for x in range(-ring, ring + 1)),
                    *((x, ring) for x in range(-ring, ring + 1)),
                    *((-ring, y) for y in range(-ring + 1, ring)),
                    *((ring, y) for y in range(-ring + 1, ring)),
                ]
                found = None
                for x_offset, y_offset in offsets:
                    candidate = origin + step * np.array([x_offset, y_offset], dtype=np.float64)
                    if anchor_origin is not None and (
                        np.linalg.norm(candidate - anchor_origin) > max_anchor_shift
                    ):
                        continue
                    colliding, _, _ = collision_response(index, candidate)
                    if not colliding:
                        found = candidate
                        break
                if found is not None:
                    break
            if found is None:
                raise ValueError("collision constraints cannot be satisfied within anchor bounds")
            positions[index] = found
        cell = (
            math.floor(float(positions[index, 0]) / cell_size),
            math.floor(float(positions[index, 1]) / cell_size),
        )
        cells[cell].append(index)


def _has_overlaps(positions: np.ndarray, radii: np.ndarray, pad: float) -> bool:
    """Return whether any pair is closer than its hard minimum distance."""
    if len(radii) < 2:
        return False
    cell_size = max(float(2.0 * radii.max() + pad), 1.0)
    cells: dict[tuple[int, int], list[int]] = defaultdict(list)
    for index, (x, y) in enumerate(positions):
        cells[(math.floor(float(x) / cell_size), math.floor(float(y) / cell_size))].append(index)
    for cell in sorted(cells):
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                other_cell = (cell[0] + dx, cell[1] + dy)
                if other_cell not in cells or other_cell < cell:
                    continue
                for first in cells[cell]:
                    for second in cells[other_cell]:
                        if other_cell == cell and second <= first:
                            continue
                        first_index, second_index = min(first, second), max(first, second)
                        minimum = float(radii[first_index] + radii[second_index] + pad)
                        if (
                            np.linalg.norm(positions[second_index] - positions[first_index])
                            < minimum - 1.0e-8
                        ):
                            return True
    return False


def _simulate(
    nodes: list[LayoutNode],
    edges: list[LayoutEdge],
    positions: np.ndarray,
    *,
    prior: Mapping[str, Point],
    pins: Mapping[str, Point],
    params: LayoutParams,
    iterations: int,
    fixed_ids: set[str] | None = None,
) -> np.ndarray:
    model = _force_model(nodes, edges, params)
    index_by_id = {node.id: index for index, node in enumerate(nodes)}
    radii = np.asarray([node.radius for node in nodes], dtype=np.float64)
    mean_radius = max(float(radii.mean()) if radii.size else 1.0, 1.0)
    charges = math.sqrt(params.q0) * radii / mean_radius
    masses = np.ones(len(nodes), dtype=np.float64)
    anchors = set(prior) & set(index_by_id)
    for node_id in anchors:
        masses[index_by_id[node_id]] = params.anchor_mass
    pinned = set(pins) & set(index_by_id)
    fixed = (set(fixed_ids or ()) | pinned) & set(index_by_id)
    for node_id in fixed:
        masses[index_by_id[node_id]] = np.inf
    inverse_mass = np.divide(1.0, masses, out=np.zeros_like(masses), where=np.isfinite(masses))
    anchor_points = {
        index_by_id[node_id]: np.asarray(point, dtype=np.float64)
        for node_id, point in prior.items()
        if node_id in index_by_id and node_id not in pinned
    }
    fixed_points = {
        index_by_id[node_id]: np.asarray(point, dtype=np.float64)
        for node_id, point in pins.items()
        if node_id in index_by_id
    }
    if fixed_ids:
        for node_id in fixed_ids - pinned:
            if node_id in index_by_id:
                fixed_points[index_by_id[node_id]] = positions[index_by_id[node_id]].copy()
    for index, point in fixed_points.items():
        positions[index] = point

    dt = 0.5
    velocity = np.zeros_like(positions)
    acceleration = _forces(positions, model, charges, params) * inverse_mass[:, None]
    for iteration in range(iterations):
        cooling = 1.0 - iteration / max(iterations, 1)
        velocity += 0.5 * acceleration * dt
        velocity *= params.damping
        positions += velocity * dt
        for index, point in fixed_points.items():
            positions[index] = point
        for index, point in anchor_points.items():
            delta = positions[index] - point
            distance = float(np.linalg.norm(delta))
            if distance > params.max_anchor_shift:
                positions[index] = point + delta * (params.max_anchor_shift / distance)
        next_acceleration = _forces(positions, model, charges, params) * inverse_mass[:, None]
        velocity += 0.5 * next_acceleration * dt
        velocity *= params.damping * cooling
        for index in fixed_points:
            velocity[index] = 0.0
        acceleration = next_acceleration
    _collision_pass(
        positions,
        radii,
        inverse_mass,
        params.collision_pad,
        anchor_points=anchor_points,
        fixed_points=fixed_points,
        max_anchor_shift=params.max_anchor_shift,
    )
    if _has_overlaps(positions, radii, params.collision_pad):
        raise ValueError("collision solver returned overlapping nodes")
    return positions


def compute_layout(
    nodes: Sequence[LayoutNode],
    edges: Sequence[LayoutEdge],
    *,
    prior: Mapping[str, Point],
    pins: Mapping[str, Point],
    params: LayoutParams,
    seed: int,
) -> dict[str, Point]:
    """Compute stable positions; prior nodes are capped anchors and pins never move."""
    ordered_nodes, ordered_edges = _validate_inputs(nodes, edges, seed)
    if not ordered_nodes:
        return {}
    rng = make_rng(seed, "layout.compute")
    positions = _initial_positions(ordered_nodes, ordered_edges, prior, pins, params, rng)
    positions = _simulate(
        ordered_nodes,
        ordered_edges,
        positions,
        prior=prior,
        pins=pins,
        params=params,
        iterations=params.iterations,
    )
    return {
        node.id: (round(float(positions[index, 0]), 2), round(float(positions[index, 1]), 2))
        for index, node in enumerate(ordered_nodes)
    }


def relax_local(
    nodes: Sequence[LayoutNode],
    edges: Sequence[LayoutEdge],
    *,
    positions: Mapping[str, Point],
    pins: Mapping[str, Point],
    changed: Sequence[tuple[str, str]],
    params: LayoutParams,
    seed: int,
) -> dict[str, Point]:
    """Relax changed-edge endpoints and one-hop neighbours; hold all other nodes fixed."""
    ordered_nodes, ordered_edges = _validate_inputs(nodes, edges, seed)
    if not ordered_nodes:
        return {}
    index_by_id = {node.id: index for index, node in enumerate(ordered_nodes)}
    if set(positions) != set(index_by_id):
        raise ValueError("positions must contain exactly the layout node IDs")
    adjacency: dict[str, set[str]] = defaultdict(set)
    for edge in ordered_edges:
        adjacency[edge.a].add(edge.b)
        adjacency[edge.b].add(edge.a)
    mobile: set[str] = set()
    for a, b in changed:
        if a not in index_by_id or b not in index_by_id:
            raise ValueError(f"changed edge {a!r}—{b!r} refers to an unknown node")
        mobile.update((a, b))
        mobile.update(adjacency[a])
        mobile.update(adjacency[b])
    fixed = set(index_by_id) - mobile
    vector = np.asarray([positions[node.id] for node in ordered_nodes], dtype=np.float64)
    moved = _simulate(
        ordered_nodes,
        ordered_edges,
        vector,
        prior={},
        pins=pins,
        params=params,
        iterations=params.local_iterations,
        fixed_ids=fixed,
    )
    return {
        node.id: (round(float(moved[index, 0]), 2), round(float(moved[index, 1]), 2))
        for index, node in enumerate(ordered_nodes)
    }
