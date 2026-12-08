/** Hide weak links only for a dense view at overview zoom. */
export function edgeLevelOfDetail(edges, zoom, visibleCount = edges.length) {
  if (visibleCount <= 1200 || zoom > 1.5) return { edges: [...edges], hidden: 0 };
  const kept = edges.filter((edge) => Number(edge.strength ?? edge.computed_strength ?? 0) >= 0.3);
  return { edges: kept, hidden: edges.length - kept.length };
}
