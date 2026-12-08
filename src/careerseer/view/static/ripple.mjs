/** Build a deterministic, value-first ripple schedule from an EditResult. */
export function scheduleRipple(postingId, adjusted, edges = []) {
  const distances = new Map([[postingId, 0]]);
  const adjacency = new Map();
  for (const edge of edges) {
    const a = String(edge.a), b = String(edge.b);
    if (!adjacency.has(a)) adjacency.set(a, []);
    if (!adjacency.has(b)) adjacency.set(b, []);
    adjacency.get(a).push(b); adjacency.get(b).push(a);
  }
  const queue = [postingId];
  while (queue.length) {
    const current = queue.shift();
    const hop = distances.get(current);
    if (hop >= 2) continue;
    for (const neighbor of (adjacency.get(current) ?? []).sort()) {
      if (!distances.has(neighbor)) {
        distances.set(neighbor, hop + 1);
        queue.push(neighbor);
      }
    }
  }
  const deltaById = new Map(adjusted.map(([id, delta]) => [id, Number(delta)]));
  const events = [{ posting_id: postingId, delta: deltaById.get(postingId) ?? 0, hop: 0, at_ms: 0 }];
  const others = [...deltaById.entries()]
    .filter(([id]) => id !== postingId && (distances.get(id) ?? Infinity) <= 2)
    .map(([id, delta]) => ({ posting_id: id, delta, hop: distances.get(id) }))
    .sort((a, b) => a.hop - b.hop || a.posting_id.localeCompare(b.posting_id));
  for (const event of others) events.push({ ...event, at_ms: event.hop * 150 });
  return events;
}
