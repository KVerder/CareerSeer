/** Return visibility levels for the view's semantic zoom thresholds. */
export function semanticZoom(zoom) {
  if (zoom < 0.6) return { level: "territory", labels: false, clusterNames: true, nodes: true };
  if (zoom > 1.5) return { level: "detail", labels: true, clusterNames: true, nodes: true };
  return { level: "overview", labels: true, clusterNames: true, nodes: true };
}
