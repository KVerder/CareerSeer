/** Pure filtering. It never changes the supplied node coordinates. */
export function filterLeads(leads, filters = {}) {
  const query = String(filters.query ?? "").trim().toLocaleLowerCase();
  const clusters = new Set(filters.clusterIds ?? []);
  const minimum = Number(filters.minimumScore ?? 0);
  return leads.filter((lead) => {
    if (filters.newOnly && !lead.new) return false;
    if (filters.openOnly && !["open", ""].includes(String(lead.status ?? "open").toLowerCase())) return false;
    if (clusters.size && !clusters.has(lead.cluster_id)) return false;
    if (Number(lead.final_score ?? 0) < minimum) return false;
    if (query) {
      const haystack = [lead.title, lead.company, lead.location].join(" ").toLocaleLowerCase();
      if (!haystack.includes(query)) return false;
    }
    return true;
  });
}
