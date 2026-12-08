/** Produce text content only, keeping the score first as required by the brief. */
export function tooltipText(lead) {
  const score = Number(lead.final_score ?? 0).toFixed(2);
  const location = lead.location ? ` · ${lead.location}` : "";
  const status = lead.new ? " · NEW" : String(lead.status ?? "open").toLowerCase() !== "open" ? " · closed" : "";
  const cluster = lead.cluster_name ? ` · ${lead.cluster_name}` : "";
  return `${score} · ${lead.title ?? "Untitled role"} · ${lead.company ?? "Unknown company"}${location}${cluster}${status}`;
}
