import type {AIExtraction} from './types';
// Show detected tables only. The sheet offers an explicit Add feature action
// for omitted tables, so an operator can still record any exceptional feature.
import {applicableFeature} from './costRelevance.ts';
export function showCostFeature(data:AIExtraction,_category:string,key:keyof AIExtraction):boolean{
 const items=data[key];
 return Array.isArray(items)&&items.some(item=>typeof item==='object'&&item!==null?applicableFeature(item as Record<string,unknown>):String(item??'').trim()!=='');
}
export function showCostThickness(data:AIExtraction,category:string):boolean{
 return Number(data.thickness_mm)>0||['Sheet Metal','Plate Fabrication','Piping','Pressure Vessel & Tank'].includes(category);
}
