/**
 * Trigger-label classification for chip color-coding. Hue encodes *what kind*
 * of thing was seen so the list is scannable at a glance:
 *   person  -> coral   (the thing you most want to notice)
 *   vehicle -> sky
 *   animal  -> mint
 *   other   -> slate
 * The category name maps to a `chip--{category}` CSS class.
 */
export type LabelCategory = "person" | "vehicle" | "animal" | "other";

const CATEGORY: Record<string, LabelCategory> = {
  person: "person",
  people: "person",
  pedestrian: "person",

  car: "vehicle",
  truck: "vehicle",
  bus: "vehicle",
  motorcycle: "vehicle",
  motorbike: "vehicle",
  bicycle: "vehicle",
  bike: "vehicle",
  vehicle: "vehicle",

  cat: "animal",
  dog: "animal",
  bird: "animal",
  horse: "animal",
  animal: "animal",
};

export function labelCategory(label: string): LabelCategory {
  return CATEGORY[label.trim().toLowerCase()] ?? "other";
}