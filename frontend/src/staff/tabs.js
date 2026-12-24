import { ref } from "vue";

export const STAFF_TABS = [
  { key: "overview", label: "总览" },
  { key: "people", label: "人物履历" },
  { key: "leadership", label: "企划沿革" },
  { key: "matrix", label: "企划换届矩阵" },
  { key: "core", label: "核心人物热度" },
  { key: "anime", label: "动画 Staff" },
  { key: "live", label: "Live BD" },
  { key: "cd", label: "CD Staff" },
  { key: "missing", label: "待补缺口" },
];

export const VALID_STAFF_TABS = new Set(STAFF_TABS.map((item) => item.key));

export const staffMissingCount = ref(null);

export const staffDrawerKeys = ["person", "anime", "live", "cd"];

export function isStaffDrawerChange(to, from) {
  if (to.path !== from.path || !/^\/staff(?:\/|$)/.test(to.path)) return false;
  const changed = Object.keys({ ...from.query, ...to.query }).filter(key => from.query[key] !== to.query[key]);
  return changed.length > 0 && changed.every(key => staffDrawerKeys.includes(key));
}

export function staffTabPath(tabKey) {
  return tabKey === "overview" ? "/staff" : `/staff/${tabKey}`;
}
