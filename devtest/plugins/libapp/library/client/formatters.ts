/**
 * Formatters for the library plugin.
 * Exported as default Record<string, CellFormatter> — auto-discovered by loader.ts.
 */

// Price range backgrounds, on the theme's tokens so they follow the light
// and the dark palette:
//   < 10   → success (budget)
//   10–20  → warning (mid-range)
//   ≥ 20   → danger  (premium)
const priceColor = (cell: any) => {
  const val = cell.getValue() as number | null;
  const el  = cell.getElement() as HTMLElement;
  if (val == null) return '';
  if      (val < 10)  el.style.backgroundColor = 'var(--kb-success-subtle)';
  else if (val < 20)  el.style.backgroundColor = 'var(--kb-warning-subtle)';
  else                el.style.backgroundColor = 'var(--kb-danger-subtle)';
  return String(val);
};

export default { price_color: priceColor };
