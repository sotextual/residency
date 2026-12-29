export const SCHEMA = 1;
export const kinds = {
  media: {label: "Downloaded media", disruption: 1, advice: "Remove offline downloads inside the app only if you can re-download them."},
  web: {label: "Use web version", disruption: 2, advice: "Try the official website first. If it meets your needs, consider manually offloading the native app."},
  move: {label: "Move to another device", disruption: 3, advice: "Copy to a separate drive or device, verify the copy, and retain an independent backup before removing the local copy."},
  app: {label: "Offload app", disruption: 4, advice: "Use your OS's supported offload/uninstall option. Confirm data retention and reinstall availability first."},
  system: {label: "System / Apple Intelligence", disruption: 999, advice: "Review only in your device's official settings. System-managed storage is not counted as reclaimable."},
};
const numeric = (x) => typeof x === "number" && Number.isFinite(x) && x >= 0;
export const makeDevice = (id, name, type) => ({
  id, name, type, capacity: null, free: null, reserve: 5, update: 0, growth: 0,
  ai: null, measuredAt: null, items: []
});
export const fresh = () => ({schema: SCHEMA, active: "iphone", devices: [
  makeDevice("iphone", "iPhone", "iphone"), makeDevice("desktop", "Desktop", "desktop")
]});
export const fmt = n => Number.isFinite(n) ? `${n.toLocaleString(undefined,{maximumFractionDigits:2})} GB` : "—";

export function evaluate(device) {
  const ready = numeric(device.capacity) && device.capacity > 0 && numeric(device.free) && device.free <= device.capacity
    && [device.reserve, device.update, device.growth].every(numeric);
  const target = device.reserve + device.update + device.growth;
  if (!ready) return {ready: false, target, needed: null, estimated: 0, remaining: null, picked: [], awaiting: []};
  const needed = Math.max(0, target - device.free);
  const awaiting = device.items.filter(i => i.done);
  const candidates = device.items.filter(i => !i.done && i.eligible && i.kind !== "system" && i.size > 0)
    .sort((a,b) => kinds[a.kind].disruption - kinds[b.kind].disruption || b.size-a.size || a.id.localeCompare(b.id));
  let estimated = 0;
  const picked = [];
  for (const candidate of candidates) {
    if (estimated + 1e-9 >= needed) break;
    picked.push(candidate);
    estimated += candidate.size;
  }
  estimated = Math.min(estimated, Math.max(0, device.capacity-device.free));
  return {ready, target, needed, estimated, remaining: Math.max(0, needed-estimated), picked, awaiting};
}

export function validUrl(raw) {
  if (!raw) return "";
  try {
    const url = new URL(raw);
    return url.protocol === "https:" && !url.username && !url.password ? url.href : "";
  } catch { return ""; }
}
function safeText(v, n=100) { return typeof v === "string" && v.trim().length > 0 && v.length <= n; }
export function validate(data) {
  if (!data || data.schema !== SCHEMA || !Array.isArray(data.devices) || data.devices.length < 1 || data.devices.length > 20) throw Error("Unsupported snapshot format.");
  const ids = new Set();
  for (const d of data.devices) {
    if (!safeText(d.id) || ids.has(d.id) || !safeText(d.name) || !["iphone","desktop"].includes(d.type)) throw Error("Invalid device.");
    ids.add(d.id);
    for (const field of ["capacity","free","ai"]) if (d[field] !== null && !numeric(d[field])) throw Error("Invalid measured storage.");
    if (d.capacity !== null && (d.capacity <= 0 || (d.free !== null && d.free > d.capacity))) throw Error("Invalid capacity or available storage.");
    if (![d.reserve,d.update,d.growth].every(numeric)) throw Error("Invalid reserve.");
    if (d.measuredAt !== null && (typeof d.measuredAt !== "string" || !Number.isFinite(Date.parse(d.measuredAt)))) throw Error("Invalid measurement time.");
    if (!Array.isArray(d.items) || d.items.length > 500) throw Error("Invalid candidate list.");
    const itemIds = new Set();
    for (const i of d.items) {
      if (!safeText(i.id) || itemIds.has(i.id) || !safeText(i.name) || !Object.hasOwn(kinds,i.kind) || !numeric(i.size) || typeof i.eligible !== "boolean" || typeof i.done !== "boolean") throw Error("Invalid candidate.");
      itemIds.add(i.id);
      if (typeof i.url !== "string" || (i.url && !validUrl(i.url))) throw Error("Invalid shortcut URL.");
    }
  }
  if (!ids.has(data.active)) data.active = data.devices[0].id;
  return data;
}
export function mergeSnapshot(state, data) {
  const incoming = validate(data);
  for (const d of incoming.devices) {
    const old = state.devices.find(x => x.id === d.id);
    if (!old) state.devices.push(d);
    else {
      // Desktop probe updates measurements only if it declares itself one.
      if (data.source === "desktop-probe") Object.assign(old, {capacity:d.capacity, free:d.free, measuredAt:d.measuredAt});
      else state.devices[state.devices.indexOf(old)] = d;
    }
  }
  validate(state);
  state.active = incoming.active;
  return state;
}
