import { labelCategory } from "../lib/labels";

/** A single trigger label, color-coded by category (person/vehicle/animal/other). */
export function Chip({ label }: { label: string }): JSX.Element {
  const category = labelCategory(label);
  return <span className={`chip chip--${category}`}>{label}</span>;
}