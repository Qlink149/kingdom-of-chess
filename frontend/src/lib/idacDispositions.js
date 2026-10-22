/** IDAC Futwork disposition definitions (mirrors backend IDAC_DISPOSITION_ORDER). */

export const IDAC_DISPOSITIONS = [
  {
    key: "Dropped",
    label: "Dropped",
    statKey: "dropped_calls",
    filterKey: "Dropped",
    color: "#d25f86",
    borderClass: "border-red-500",
    badgeClass: "border bg-orange-900/30 text-orange-300 border-orange-500/30",
  },
  {
    key: "Busy",
    label: "Busy",
    statKey: "busy_calls",
    filterKey: "Busy",
    color: "#f59e0b",
    borderClass: "border-amber-500",
    badgeClass: "border bg-yellow-900/30 text-yellow-300 border-yellow-500/30",
  },
  {
    key: "No Answer",
    label: "NA",
    statKey: "na_calls",
    filterKey: "No Answer",
    color: "#b5a6f6",
    borderClass: "border-gray-500",
    badgeClass: "border-0 bg-[#3E4C6E] text-white font-semibold",
  },
  {
    key: "Wrong Number",
    label: "Wrong Number",
    statKey: "wrong_number_calls",
    filterKey: "Wrong Number",
    color: "#1B4F8C",
    borderClass: "border-purple-500",
    badgeClass: "border bg-purple-900/30 text-purple-300 border-purple-500/30",
  },
  {
    key: "Follow Up",
    label: "Follow Up",
    statKey: "follow_up_calls",
    filterKey: "Follow Up",
    color: "#E8771A",
    borderClass: "border-orange-500",
    badgeClass: "border-0 bg-[#E8771A] text-white font-semibold",
  },
  {
    key: "Callback Requested",
    label: "Callback Requested",
    statKey: "callback_calls",
    filterKey: "Callback Requested",
    color: "#F6B26B",
    borderClass: "border-amber-400",
    badgeClass: "border-0 bg-[#1B3A6B] text-white font-semibold",
  },
  {
    key: "Demo Booked",
    label: "Demo Booked",
    statKey: "demo_booked_calls",
    filterKey: "Demo Booked",
    color: "#22b07d",
    borderClass: "border-emerald-500",
    badgeClass: "border-0 bg-[#157A45] text-white font-semibold",
  },
  {
    key: "Interested",
    label: "Interested",
    statKey: "interested_calls",
    filterKey: "Interested",
    color: "#22b07d",
    borderClass: "border-emerald-500",
    badgeClass: "border-0 bg-[#157A45] text-white font-semibold",
  },
  {
    key: "Not Interested",
    label: "Not Interested",
    statKey: "not_interested_calls",
    filterKey: "Not Interested",
    color: "#d25f86",
    borderClass: "border-rose-500",
    badgeClass: "border-0 bg-[#B42318] text-white font-semibold",
  },
  {
    key: "No Engagement",
    label: "No Engagement",
    statKey: "no_engagement_calls",
    filterKey: "No Engagement",
    color: "#8AA9D1",
    borderClass: "border-slate-500",
    badgeClass: "border-0 bg-[#3E4C6E] text-white font-semibold",
  },
  {
    key: "Unclear",
    label: "Unclear",
    statKey: "unclear_calls",
    filterKey: "Unclear",
    color: "#8AA9D1",
    borderClass: "border-slate-500",
    badgeClass: "border-0 bg-[#3E4C6E] text-white font-semibold",
  },
];

export const IDAC_DISPOSITION_KEYS = IDAC_DISPOSITIONS.map((d) => d.key);

export const IDAC_DISPOSITION_FILTER_OPTIONS = IDAC_DISPOSITIONS.map((d) => d.filterKey);

const BADGE_BY_KEY = Object.fromEntries(
  IDAC_DISPOSITIONS.flatMap((d) => [
    [d.key, d.badgeClass],
    [d.label, d.badgeClass],
    [d.filterKey, d.badgeClass],
  ])
);

/** Badge classes for raw disposition strings (incl. Futwork aliases like Na). */
export function getIdacDispositionBadgeClass(disposition) {
  const raw = String(disposition || "").trim();
  if (!raw) return "border-0 bg-[#3E4C6E] text-white font-semibold";
  if (BADGE_BY_KEY[raw]) return BADGE_BY_KEY[raw];
  const lower = raw.toLowerCase();
  if (lower === "failed") return "border-0 bg-[#B42318] text-white font-semibold";
  if (lower === "na" || lower === "no answer") return BADGE_BY_KEY["No Answer"];
  const match = IDAC_DISPOSITIONS.find(
    (d) =>
      d.key.toLowerCase() === lower ||
      d.label.toLowerCase() === lower ||
      d.filterKey.toLowerCase() === lower
  );
  return match?.badgeClass || "border-0 bg-[#1B3A6B] text-white font-semibold";
}

export function normalizeDispositionChartLabel(key) {
  const raw = String(key || "").trim();
  if (!raw) return raw;
  if (raw === "No Answer") return "NA";
  return raw;
}

const BOLNA_CATEGORY_KEYS = ["Attending", "Not Attending", "General"];

function nestedLeaf(extracted, ...path) {
  let node = extracted;
  for (const key of path) {
    if (!node || typeof node !== "object") return null;
    node = node[key];
  }
  return node && typeof node === "object" ? node : null;
}

function namedLeaf(extracted, leafName) {
  for (const category of BOLNA_CATEGORY_KEYS) {
    const node = nestedLeaf(extracted, category, leafName);
    if (node) return node;
  }
  for (const group of Object.values(extracted || {})) {
    if (group && typeof group === "object" && group[leafName] && typeof group[leafName] === "object") {
      return group[leafName];
    }
  }
  return null;
}

function leafConfidence(node) {
  const n = Number(node?.confidence);
  return Number.isFinite(n) ? n : 0;
}

/** Resolve Attending / Not Attending from call.disposition or Bolna extracted_data. */
const LEGACY_DISPOSITIONS = {
  Attending: "Interested",
  "Not Attending": "Not Interested",
  Cold: "Interested",
  Dormant: "Not Interested",
};

export function resolveCallDisposition(call) {
  const direct = String(call?.disposition || "").trim();
  if (direct) return LEGACY_DISPOSITIONS[direct] || direct;
  const extracted = call?.extracted_data || call?.extractedData;
  if (!extracted || typeof extracted !== "object") return "";

  const att = namedLeaf(extracted, "Attending");
  const natt = namedLeaf(extracted, "Not Attending");
  const attConf = leafConfidence(att);
  const nattConf = leafConfidence(natt);
  if (attConf >= 0.5 || nattConf >= 0.5) {
    return attConf >= nattConf ? "Interested" : "Not Interested";
  }

  const summary = String(
    nestedLeaf(extracted, "General", "Call Summary")?.subjective || ""
  ).toLowerCase();
  if (!summary) return "";
  if (
    ["will not attend", "not attending", "not interested", "declined", "said no"].some((h) =>
      summary.includes(h)
    )
  ) {
    return "Not Interested";
  }
  if (
    [
      "expressed interest in attending",
      "confirmed attendance",
      "will attend",
      "agreed to attend",
      "user expressed interest",
      "user confirmed",
    ].some((h) => summary.includes(h))
  ) {
    return "Interested";
  }
  return "";
}
