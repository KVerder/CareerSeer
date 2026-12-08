/** Greedy, deterministic label placement with a non-overlap guarantee. */
export function placeLabels(nodes, { width = 1200, height = 760, zoom = 1, limit = 12 } = {}) {
  if (zoom < 0.6) return [];
  const sorted = [...nodes].sort((a, b) => {
    const priority = (node) => node.selected ? 0 : node.hovered ? 1 : node.neighbor ? 2 : 3;
    return priority(a) - priority(b)
      || Number(b.final_score ?? 0) - Number(a.final_score ?? 0)
      || String(a.posting_id).localeCompare(String(b.posting_id));
  });
  const chosen = zoom > 1.5
    ? sorted
    : sorted.filter((node, index) => node.selected || node.hovered || node.neighbor || index < limit);
  const placed = [];
  const occupied = [];
  for (const node of chosen) {
    const text = String(node.title ?? "");
    const label = text.length > 30 ? `${text.slice(0, 29)}…` : text;
    const size = Number(node.labelSize ?? 12);
    const box = { width: Math.min(width, Math.max(24, label.length * size * 0.57)), height: size + 5 };
    const rightX = Number(node.x) + Number(node.radius ?? 8) + 7;
    const leftX = Number(node.x) - Number(node.radius ?? 8) - 7 - box.width;
    const candidates = [
      { x: rightX, y: Number(node.y) - box.height / 2, side: "right" },
      { x: leftX, y: Number(node.y) - box.height / 2, side: "left" },
    ].filter((candidate) => candidate.x >= 2 && candidate.x + box.width <= width - 2
      && candidate.y >= 2 && candidate.y + box.height <= height - 2);
    const candidate = candidates.find((rect) => occupied.every((prior) => !overlaps(rect, box, prior)));
    if (!candidate) continue;
    const record = { posting_id: node.posting_id, text: label, ...candidate, ...box };
    placed.push(record);
    occupied.push(record);
  }
  return placed;
}

function overlaps(rect, box, prior) {
  return rect.x < prior.x + prior.width && rect.x + box.width > prior.x
    && rect.y < prior.y + prior.height && rect.y + box.height > prior.y;
}
