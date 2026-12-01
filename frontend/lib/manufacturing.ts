import type { AIExtraction, CostRow } from './types';
export const categories = ['Review Required','Sheet Metal','Piping','CNC Machining','Turning','Structural Fabrication','Plate Fabrication','Pressure Vessel & Tank','Casting','Forging','Extrusion','Additive Manufacturing','Standard Components','Assembly'];
export const scopes = ['Complete manufacturing','Customer-supplied raw material','Customer-supplied components','Welding only','Machining only','Assembly only','Surface finishing only'];
export function scopedRows(rows: CostRow[], scope: string): CostRow[] {
  if (scope === scopes[0]) return rows;
  return rows.filter(row => {
    const cat = row.category.toUpperCase();
    const text = `${row.item} ${row.rateId || ''}`;
    if (scope === scopes[1]) return cat !== 'MATERIAL';
    if (scope === scopes[2]) return cat !== 'MATERIAL' && (cat !== 'OTHER' || !row.id.startsWith('bom-purchase-'));
    if (cat === 'MATERIAL' || row.id.startsWith('bom-purchase-')) return false;
    if (scope === scopes[3]) return /weld|\btig\b|\bmig\b|\bqc\b|inspection|shielding gas|filler/i.test(text);
    if (scope === scopes[4]) return /machin|mill|turn|drill|boring|thread|tap|chamfer|inspection|\bqc\b/i.test(text);
    if (scope === scopes[5]) return /assembl|fasten|inspection|\bqc\b/i.test(text);
    if (scope === scopes[6]) return /finish|polish|grind|coat|passivat|deburr|inspection|\bqc\b/i.test(text);
    return true;
  });
}
export function categoryOf(data?: AIExtraction | null): string {
  const selected = data?.manufacturing_category;
  if (selected && categories.includes(selected) && selected !== 'Review Required') return selected;
  if (data?.manual_review_fields?.manufacturing_category) return 'Review Required';
  const form = data?.part_form && data.part_form !== 'Unknown' ? data.part_form : data?.engineering_intelligence?.part_form;
  const primary = data?.primary_manufacturing_type || data?.engineering_intelligence?.primary_manufacturing_type;
  if (form === 'Assembly') return 'Assembly';
  if (form === 'Tube / Pipe' || primary === 'Tube / Pipe Fabrication') return 'Piping';
  if (form === 'Sheet' || form === 'Enclosure / Cover' || primary === 'Sheet-Metal Fabrication' || data?.bends?.length) return 'Sheet Metal';
  if (form === 'Plate') return 'Plate Fabrication';
  if (form === 'Frame') return 'Structural Fabrication';
  if (form === 'Standard Part' || primary === 'Purchased / Standard Part') return 'Standard Components';
  if (form === 'Casting') return 'Casting';
  if (form === 'Shaft / Cylindrical') return 'Turning';
  if (['Block / Prismatic','Flange','Gear'].includes(form || '')) return 'CNC Machining';
  if (primary === 'CNC Turning') return 'Turning';
  if (primary === 'CNC Milling' || primary === 'General Machining') return 'CNC Machining';
  if (primary && categories.includes(primary) && primary !== 'Review Required') return primary;
  // A specific product name can support a provisional classification, but
  // generic file types or geometry-free failures cannot establish a category.
  const title = String(data?.description || '').replace(/_/g,' ');
  const patterns: [string, RegExp][] = [
    ['Piping', /\b(?:tube|pipe|piping|pipe spool)\b/i],
    ['Sheet Metal', /\b(?:sheet[ -]metal|flat pattern|bent sheet)\b/i],
    ['Plate Fabrication', /\b(?:plate blank|plate fabrication)\b/i],
    ['Turning', /\b(?:turned shaft|cnc turning|lathe)\b/i],
    ['CNC Machining', /\b(?:cnc machining|cnc milling|milled block)\b/i],
    ['Structural Fabrication', /\b(?:structural frame|structural fabrication)\b/i],
    ['Pressure Vessel & Tank', /\b(?:pressure vessel|tank fabrication)\b/i],
    ['Casting', /\b(?:casting|cast blank)\b/i],
    ['Forging', /\b(?:forging|forged billet)\b/i],
    ['Extrusion', /\b(?:extrusion|extruded profile)\b/i],
    ['Additive Manufacturing', /\b(?:additive manufacturing|3d printed)\b/i],
    ['Standard Components', /\b(?:standard component|purchased part)\b/i],
    ['Assembly', /\b(?:assembly drawing|general arrangement)\b/i],
  ];
  const matches = patterns.filter(([,pattern]) => pattern.test(title));
  return matches.length === 1 ? matches[0][0] : 'Review Required';
}
