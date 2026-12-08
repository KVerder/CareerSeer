const decoder = new TextDecoder("utf-8");
const allowedSheets = new Set(["Leads", "Edges", "Clusters", "Breakdown", "Companies", "Runs", "Meta", "How to use"]);

/** Read a small XLSX archive without browser XML APIs or third-party dependencies. */
export async function readCareerSeerWorkbook(input) {
  const entries = await unzip(input);
  const workbookXml = await readText(entries, "xl/workbook.xml");
  const relationshipsXml = await readText(entries, "xl/_rels/workbook.xml.rels");
  const sharedXml = entries.has("xl/sharedStrings.xml")
    ? await readText(entries, "xl/sharedStrings.xml") : "";
  const sharedStrings = parseSharedStrings(sharedXml);
  const targets = parseRelationships(relationshipsXml);
  const sheetRefs = parseSheetRefs(workbookXml);
  const sheets = {};
  for (const { name, relationId } of sheetRefs) {
    if (!allowedSheets.has(name)) continue;
    const target = targets.get(relationId);
    if (!target) continue;
    const sheetPath = normalizeWorkbookTarget(target);
    const xml = await readText(entries, sheetPath);
    sheets[name] = parseSheet(xml, sharedStrings);
  }
  return { sheets };
}

/** Convert C1 worksheet rows into the model consumed by the page. */
export function workbookToModel(workbook) {
  const sheetRows = workbook.sheets ?? {};
  const objectRows = (name) => {
    const rows = sheetRows[name] ?? [];
    if (!rows.length) return [];
    const headers = rows[0].map((value) => String(value ?? ""));
    return rows.slice(1).filter((row) => row.some((cell) => cell !== null && cell !== ""))
      .map((row) => Object.fromEntries(headers.map((header, index) => [header, row[index] ?? null]).filter(([key]) => key)));
  };
  const breakdownById = new Map();
  for (const row of objectRows("Breakdown")) {
    const key = String(row.posting_id ?? "");
    if (!breakdownById.has(key)) breakdownById.set(key, []);
    breakdownById.get(key).push(row);
  }
  const leads = objectRows("Leads").map((lead) => ({
    ...lead,
    breakdown: (breakdownById.get(String(lead.posting_id ?? "")) ?? [])
      .sort((a, b) => String(a.kind).localeCompare(String(b.kind)) || String(a.name).localeCompare(String(b.name))),
  }));
  const meta = Object.fromEntries(objectRows("Meta").map((row) => [String(row.key), row.value]));
  return {
    meta,
    leads: leads.sort((a, b) => Number(a.rank ?? Infinity) - Number(b.rank ?? Infinity)
      || String(a.posting_id).localeCompare(String(b.posting_id))),
    edges: objectRows("Edges").sort((a, b) => String(a.a).localeCompare(String(b.a)) || String(a.b).localeCompare(String(b.b))),
    clusters: objectRows("Clusters").sort((a, b) => Number(a.slot ?? 0) - Number(b.slot ?? 0)
      || String(a.cluster_id).localeCompare(String(b.cluster_id))),
    companies: objectRows("Companies"),
    runs: objectRows("Runs"),
    how_to_use: sheetRows["How to use"] ?? [],
  };
}

async function unzip(input) {
  const bytes = input instanceof Uint8Array ? input : new Uint8Array(input);
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const end = findSignature(view, 0x06054b50, Math.max(0, bytes.length - 65557));
  if (end < 0) throw new Error("XLSX end-of-central-directory record not found");
  const count = view.getUint16(end + 10, true);
  let cursor = view.getUint32(end + 16, true);
  const entries = new Map();
  for (let item = 0; item < count; item += 1) {
    if (view.getUint32(cursor, true) !== 0x02014b50) throw new Error("Invalid XLSX central directory");
    const method = view.getUint16(cursor + 10, true);
    const compressedSize = view.getUint32(cursor + 20, true);
    const nameLength = view.getUint16(cursor + 28, true);
    const extraLength = view.getUint16(cursor + 30, true);
    const commentLength = view.getUint16(cursor + 32, true);
    const localOffset = view.getUint32(cursor + 42, true);
    const name = decoder.decode(bytes.subarray(cursor + 46, cursor + 46 + nameLength));
    cursor += 46 + nameLength + extraLength + commentLength;
    if (view.getUint32(localOffset, true) !== 0x04034b50) throw new Error(`Invalid XLSX entry: ${name}`);
    const localNameLength = view.getUint16(localOffset + 26, true);
    const localExtraLength = view.getUint16(localOffset + 28, true);
    const dataOffset = localOffset + 30 + localNameLength + localExtraLength;
    const compressed = bytes.subarray(dataOffset, dataOffset + compressedSize);
    if (method === 0) entries.set(name, compressed);
    else if (method === 8) entries.set(name, await inflateRaw(compressed));
    else throw new Error(`Unsupported XLSX compression method ${method}`);
  }
  return entries;
}

function findSignature(view, signature, start) {
  for (let index = view.byteLength - 22; index >= start; index -= 1) {
    if (view.getUint32(index, true) === signature) return index;
  }
  return -1;
}

async function inflateRaw(bytes) {
  if (typeof DecompressionStream !== "function") throw new Error("This runtime does not support XLSX deflate-raw");
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

async function readText(entries, name) {
  const bytes = entries.get(name);
  if (!bytes) throw new Error(`XLSX entry is missing: ${name}`);
  return decoder.decode(bytes);
}

function normalizeWorkbookTarget(target) {
  const normalized = target.replaceAll("\\", "/").replace(/^\//, "");
  if (normalized.startsWith("xl/")) return normalized;
  return `xl/${normalized}`;
}

function* xmlTokens(xml) {
  let cursor = 0;
  while (cursor < xml.length) {
    const open = xml.indexOf("<", cursor);
    if (open < 0) {
      if (cursor < xml.length) yield { type: "text", value: xml.slice(cursor) };
      break;
    }
    if (open > cursor) yield { type: "text", value: xml.slice(cursor, open) };
    if (xml.startsWith("<!--", open)) {
      const close = xml.indexOf("-->", open + 4);
      cursor = close < 0 ? xml.length : close + 3;
      continue;
    }
    const close = xml.indexOf(">", open + 1);
    if (close < 0) break;
    const raw = xml.slice(open + 1, close).trim();
    cursor = close + 1;
    if (!raw || raw.startsWith("?") || raw.startsWith("!")) continue;
    if (raw.startsWith("/")) {
      yield { type: "end", name: raw.slice(1).trim() };
      continue;
    }
    const selfClosing = raw.endsWith("/");
    const body = selfClosing ? raw.slice(0, -1).trim() : raw;
    const separator = body.search(/\s/);
    const name = separator < 0 ? body : body.slice(0, separator);
    const attributes = {};
    const tail = separator < 0 ? "" : body.slice(separator + 1);
    const attributePattern = /([^\s=]+)\s*=\s*(["'])(.*?)\2/g;
    let match;
    while ((match = attributePattern.exec(tail)) !== null) attributes[match[1]] = decodeXml(match[3]);
    yield { type: "start", name, attributes, selfClosing };
    if (selfClosing) yield { type: "end", name };
  }
}

function decodeXml(value) {
  return value.replace(/&(#x[\da-f]+|#\d+|amp|lt|gt|quot|apos);/gi, (whole, entity) => {
    const lower = entity.toLowerCase();
    if (lower === "amp") return "&";
    if (lower === "lt") return "<";
    if (lower === "gt") return ">";
    if (lower === "quot") return '"';
    if (lower === "apos") return "'";
    const codePoint = lower.startsWith("#x") ? Number.parseInt(lower.slice(2), 16) : Number.parseInt(lower.slice(1), 10);
    return Number.isFinite(codePoint) ? String.fromCodePoint(codePoint) : whole;
  });
}

function parseSharedStrings(xml) {
  const values = [];
  let inItem = false;
  let parts = [];
  let inText = false;
  for (const token of xmlTokens(xml)) {
    if (token.type === "start" && token.name === "si") { inItem = true; parts = []; }
    else if (token.type === "start" && token.name === "t" && inItem) inText = true;
    else if (token.type === "text" && inText) parts.push(decodeXml(token.value));
    else if (token.type === "end" && token.name === "t") inText = false;
    else if (token.type === "end" && token.name === "si") { values.push(parts.join("")); inItem = false; }
  }
  return values;
}

function parseRelationships(xml) {
  const values = new Map();
  for (const token of xmlTokens(xml)) {
    if (token.type === "start" && token.name.endsWith("Relationship")) {
      const id = token.attributes.Id;
      const target = token.attributes.Target;
      if (id && target) values.set(id, target);
    }
  }
  return values;
}

function parseSheetRefs(xml) {
  const values = [];
  for (const token of xmlTokens(xml)) {
    if (token.type === "start" && token.name.endsWith("sheet")) {
      const relationId = token.attributes["r:id"];
      if (token.attributes.name && relationId) values.push({ name: token.attributes.name, relationId });
    }
  }
  return values;
}

function parseSheet(xml, sharedStrings) {
  const rows = [];
  let row = null;
  let cell = null;
  let valueTag = null;
  const stack = [];
  for (const token of xmlTokens(xml)) {
    if (token.type === "start") {
      stack.push(token.name);
      if (token.name.endsWith("row")) row = [];
      if (token.name.endsWith("c")) cell = { ref: token.attributes.r ?? "", type: token.attributes.t ?? "", value: "" };
      if (["v", "t"].includes(token.name) && cell) valueTag = token.name;
    } else if (token.type === "text" && cell && valueTag && ["v", "t"].includes(valueTag)) {
      cell.value += decodeXml(token.value);
    } else if (token.type === "end") {
      const current = stack.pop();
      if ((current === "v" || current === "t") && valueTag === current) valueTag = null;
      if (current === "c" && cell && row) {
        const index = columnIndex(cell.ref);
        while (row.length <= index) row.push(null);
        row[index] = cellValue(cell, sharedStrings);
        cell = null;
      }
      if (current === "row" && row) { rows.push(row); row = null; }
    }
  }
  const width = rows[0]?.length ?? 0;
  return rows.map((values) => {
    while (values.length < width) values.push(null);
    return values;
  });
}

function columnIndex(reference) {
  const letters = reference.match(/^[A-Z]+/i)?.[0]?.toUpperCase() ?? "A";
  let value = 0;
  for (const letter of letters) value = value * 26 + letter.charCodeAt(0) - 64;
  return value - 1;
}

function cellValue(cell, sharedStrings) {
  if (cell.type === "inlineStr") return cell.value;
  if (!cell.value) return null;
  if (cell.type === "s") return sharedStrings[Number(cell.value)] ?? "";
  if (cell.type === "b") return cell.value === "1";
  if (cell.type === "e") return cell.value;
  const value = Number(cell.value);
  return Number.isFinite(value) ? value : cell.value;
}
