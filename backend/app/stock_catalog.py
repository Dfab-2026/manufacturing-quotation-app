"""Dated budget stock prices; not supplier offers. Sizes and half-stock prices
are engineering estimates unless explicitly identified as published sheets.
All amounts INR per stock unit, not INR/kg. No tax/freight assumed included.
"""
from decimal import Decimal, ROUND_HALF_UP

SS = 'https://www.sachiyasteelintl.com/stainless-steel-sheet-price.html'
GUIDE = 'https://sheetgauge.com/guide-to-ordering-sheet-metal-online/'
METAL = 'https://sheetgauge.com/metal-cost-estimator-weight-x-per-kg-price/'
# Upper end of published budget bands; do not extrapolate grade or thickness
# outside the cited sheet range. Half / quarter prices are proportional only.
SHEET = [
    ('304','AISI 304',7930,[.8,1,1.2,1.5,2,3],280,SS),
    ('304L','AISI 304L',7930,[1,1.5,2,3],295,SS),
    ('316','AISI 316',8000,[1,1.5,2,3],360,SS),
    ('316L','AISI 316L',8000,[1,1.5,2,3],360,METAL),
    ('202','AISI 202',7900,[1,1.5,2],200,SS),
    ('E250','IS 2062 E250',7850,[2,3,4,5,6,8,10,12],65,GUIDE),
    ('AL1100','AA 1100',2710,[.5,1,1.5,2,3,4,5,6],240,METAL),
    ('AL5052','AA 5052',2680,[.5,1,1.5,2,3,4,5,6],260,METAL),
    ('CU11000','C11000',8940,[1,2,3],820,METAL),
    ('BR508L','CW508L',8440,[1,2,3],650,METAL),
]
# Published 4x8 sheet price range upper bounds, using exact published format.
DIRECT = {'304':{.8:5253,1:6426,1.2:7579,1.5:9282,2:12138,3:17850},
          '202':{1:4760,1.5:6962,2:9044},'316':{1:8806,1.5:13031,2:17136,3:25704}}
SHEET_REFERENCES = {
    '304':'https://www.ostravametals.com/stainless-steel-sheet-standard-size-chart.html',
    '304L':'https://cst.gr/sheets/?lang=en', '316':'https://www.ostravametals.com/stainless-steel-sheet-standard-size-chart.html',
    '316L':'https://cst.gr/sheets/?lang=en', '202':'https://www.sachiyasteelintl.com/stainless-steel-sheet-price.html',
    'E250':'https://sheetgauge.com/steel-sheet-thickness-standards/',
    'AL1100':'https://www.navkarmet.com/aluminium-sheets.html ; https://sheetgauge.com/aluminum-sheet-weight-calculator/',
    'AL5052':'https://www.navkarmet.com/aluminium-sheets.html ; https://sheetgauge.com/aluminum-sheet-weight-calculator/',
    'CU11000':'https://www.gangametals.com/bangalore/copper-sheets.html ; https://www.shlionmetal.com/copper/c11000-copper-alloy-technical-data-sheet/',
    'BR508L':'https://www.aalco.co.uk/datasheets/Copper-and-Copper-Alloys-CW508L-Sheet_114.ashx ; https://snoy.fi/en/sn-metal-en/',
}
FORMATS = [(2000,1000,'Full'),(1000,1000,'Half'),(1000,500,'Quarter'),(2438,1219,'Full'),(1219,1219,'Half'),(2500,1250,'Full'),(1250,1250,'Half')]

def money(value):
    return float(Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))

def stock_rows():
    for code,grade,density,thicknesses,kg,source in SHEET:
        for t in thicknesses:
            extra = [(3000,1500,'Full'),(1500,1500,'Half')] if code in {'304','304L','316','316L','AL1100','AL5052'} else []
            if code in {'AL1100','AL5052','E250','CU11000'}: extra += [(2440,1220,'Full'),(1220,1220,'Half')]
            if code in {'304','316'}: extra += [(3048,1219,'Full'),(1524,1219,'Half')]
            for l,w,size in FORMATS + extra:
                mass=l*w*t*density/1e9
                direct=DIRECT.get(code,{}).get(t) if (l,w)==(2438,1219) else None
                half=DIRECT.get(code,{}).get(t) if (l,w)==(1219,1219) else None
                price=direct if direct is not None else half/2 if half is not None else money(mass*kg)
                method='Published upper indicative sheet price' if direct is not None else 'Half of published full-sheet price; not a supplier offer' if half is not None else f'Calculated from indicative budget INR {kg}/kg reference and theoretical stock mass {mass:.3f} kg; size availability not confirmed'
                yield (f'STOCK-SHEET-{code}-{l}-{w}-{t:g}', 'MATERIAL', f'Stock Sheet {l}x{w}x{t:g} mm ({size})', grade, 'sheet', price, 90, f'{method}; source consulted 2026-11-30; source price period may be earlier; confirm grade/temper/finish, tax, freight, minimum order and offcut surcharge. {source}; size/grade reference: {SHEET_REFERENCES[code]}; confirm actual availability.')
    # Form-specific published retail upper bands, not actual stock-size offers.
    import math
    source='https://www.sachiyasteelintl.com/stainless-steel-price-per-kg.html'
    for code,grade,density,tube_rate,bar_rate in [('304','AISI 304',7930,280,275),('316','AISI 316',8000,445,380),('316L','AISI 316L',8000,445,380)]:
        for length in (3000,6000):
            for diameter in (6,8,10,12,16,20,25,30,40,50,60,80,100):
                mass=math.pi*diameter**2/4*length*density/1e9
                yield (f'STOCK-BAR-{code}-{length}-{diameter}', 'MATERIAL', f'Stock Round Bar {length}x{diameter} mm',grade,'bar',money(mass*bar_rate),90,f'Budget estimate from published INR {bar_rate}/kg round bar retail band; stock availability, tolerance and condition unconfirmed; 2026-11-30; {source}')
            for diameter in (12.7,19.05,25.4,38.1,50.8,63.5,76.2,101.6):
                for thickness in (1.5,2,3):
                    mass=math.pi*(diameter**2-(diameter-2*thickness)**2)/4*length*density/1e9
                    yield (f'STOCK-TUBE-{code}-{length}-{diameter:g}-{thickness:g}', 'MATERIAL', f'Stock Tube {length}x{diameter:g}x{thickness:g} mm',grade,'length',money(mass*tube_rate),90,f'Budget estimate using published seamless pipe retail band INR {tube_rate}/kg; not a sanitary or weld-standard supplier offer; confirm specification and availability; 2026-11-30; {source}')
