// One catalog/recipe file is shared by the browser, server and Blender worker.
import definitions from "./furniture-definitions.json" with { type: "json" };

export const CATALOG = definitions.catalog;
export const FAMILIES = definitions.families;
export const LEGACY_TYPES = definitions.legacy_types;
export const TYPES = Object.freeze(Object.fromEntries([
  ...Object.entries(CATALOG).map(([kind, entry]) => [kind, entry.name]), ["custom", "自定义家具"],
]));

export function categoryLabel(item) {
  return item.type === "custom" ? item.category : TYPES[item.type];
}

export function validateCatalogResponse(data) {
  if (data?.max_per_type !== 1 || !Array.isArray(data.items) || data.items.length < 1 || data.items.length > Object.keys(CATALOG).length ||
      new Set(data.items.map(item => item?.type)).size !== data.items.length || data.items.some(item => !item ||
        !Object.hasOwn(CATALOG, item.type) || typeof item.name !== "string" || !item.name.trim() ||
        ![item.width_m, item.depth_m, item.height_m].every(value => Number.isFinite(value) && value > 0))) {
    throw new Error("家具目录格式有误，请重新读取。");
  }
  return data.items.map(item => ({ ...item }));
}

export function validateParts(parts) {
  if (!Array.isArray(parts) || parts.length < 1 || parts.length > definitions.max_parts) {
    throw new Error("简化模型需要1～36个部件。");
  }
  const lower = [Infinity, Infinity, Infinity], upper = [-Infinity, -Infinity, -Infinity];
  for (const part of parts) {
    if (!part || typeof part !== "object" || Array.isArray(part) ||
        Object.keys(part).length !== 3 || !["size", "center", "material"].every(k => Object.hasOwn(part, k)) ||
        !definitions.materials.includes(part.material)) throw new Error("模型部件字段或材质无效。");
    if (![part.size, part.center].every(v => Array.isArray(v) && v.length === 3 && v.every(Number.isFinite))) {
      throw new Error("模型部件需要三个有限数值。");
    }
    part.size.forEach((size, axis) => {
      const center = part.center[axis], low = axis === 1 ? 0 : -.5, high = axis === 1 ? 1 : .5;
      if (size < .005 || size > 1 || center - size / 2 < low - 1e-6 || center + size / 2 > high + 1e-6) {
        throw new Error("模型部件超出单位外框或尺寸比例无效。");
      }
      lower[axis] = Math.min(lower[axis], center - size / 2);
      upper[axis] = Math.max(upper[axis], center + size / 2);
    });
  }
  if ([...lower, ...upper].some((v, i) => Math.abs(v - [-.5, 0, -.5, .5, 1, .5][i]) > 1e-6)) {
    throw new Error("模型部件须覆盖声明的外部尺寸并接触地面。");
  }
  return parts;
}

export function validateRepresentation(item) {
  if (!Object.hasOwn(TYPES, item.type)) throw new Error("家具类型无效。");
  if (item.type !== "custom") {
    if (item.category != null || item.model_spec != null) throw new Error("目录家具不接受自定义模型覆盖。");
    return;
  }
  if (typeof item.category !== "string" || !item.category.trim() || item.category.length > 80) {
    throw new Error("自定义落地家具需要明确的类别名称。");
  }
  const spec = item.model_spec;
  if (!spec || typeof spec !== "object" || Array.isArray(spec) || !Object.hasOwn(FAMILIES, spec.family) ||
      Object.keys(spec).some(key => !["family", "parts"].includes(key))) {
    throw new Error("自定义家具的简化模型描述无效。");
  }
  if (Object.hasOwn(spec, "parts")) {
    if (!Array.isArray(spec.parts)) throw new Error("简化模型部件必须是数组。");
    if (spec.parts.length) validateParts(spec.parts);
  }
}

export function modelParts(item) {
  validateRepresentation(item);
  const spec = item.model_spec;
  const family = item.type === "custom" ? spec.family : CATALOG[item.type].family;
  return validateParts(spec?.parts?.length ? spec.parts : FAMILIES[family].parts);
}

for (const entry of Object.values(FAMILIES)) validateParts(entry.parts);
