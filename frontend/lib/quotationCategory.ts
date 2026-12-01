/** Category selection is an operator intent, not extraction evidence. */
export const quotationCategories = [
  ['Sheet Metal', 'Flat patterns, bending, cutting and sheet stock'],
  ['Piping', 'Tube diameter, wall thickness and developed length'],
  ['CNC Machining', 'Machined components and rectangular stock'],
  ['Turning', 'Round stock, shafts and bores'],
  ['Structural Fabrication', 'Frames, sections and member cut lengths'],
  ['Plate Fabrication', 'Plate blanks and fabrication'],
  ['Pressure Vessel & Tank', 'Shells and vessel components'],
  ['Casting', 'Casting weight and yield'],
  ['Forging', 'Billet stock and forming'],
  ['Extrusion', 'Profile section and length'],
  ['Additive Manufacturing', 'Solid volume and feedstock yield'],
  ['Standard Components', 'Purchased and catalogue parts'],
  ['Assembly', 'Multi-component assemblies'],
] as const;
export function validQuotationCategory(value: unknown): string {
  return typeof value === 'string' && quotationCategories.some(([name]) => name === value) ? value : '';
}
export function categoryMismatch(selected: string, detected: string): string {
  const expected = validQuotationCategory(selected);
  const actual = validQuotationCategory(detected);
  if (!expected || !actual || expected === actual) return '';
  return `Category mismatch: detected ${actual}, but you selected ${expected}. Upload this drawing in ${actual}. Return to Upload and change category or remove this file.`;
}
export function categoryNeedsConfirmation(selected: string, detected: string): boolean {
  return Boolean(validQuotationCategory(selected) && selected !== detected);
}
