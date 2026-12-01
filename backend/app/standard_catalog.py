"""Dated INR per-piece budget references, not approved purchase quotations."""
SOURCE = 'https://kelorvalves.com/ss304-fastener-price-in-india-2026-bolt-nut-washer-rate-chart/'

def catalog_rows():
    # Selected commonly used sizes from the published price tables.
    sizes = [6,8,10,12,16,20,24]
    bolts = [[15,19,24,29,35,42],[22,28,35,42,50,60],[34,43,54,66,78,93],[52,66,84,103,122,146],[105,136,170,208,248,298],[170,221,276,338,402,483],[258,335,419,513,611,734]]
    nuts = [5,7,12,18,35,58,88]
    flat = [2,3,4,6,12,20,32]
    spring = [3,4,5,7,14,22,35]
    def row(code,name,grade,price,url,detail):
        return (f'STD-WEB-{code}','OTHER',name,grade,'piece',price, f'Web budget reference; INR/pc; checked 2026-11-28; {detail}; ex-GST; confirm availability and supplier before release. {url}')
    for i,d in enumerate(sizes):
        for length,price in zip([30,50,75,100,150,200],bolts[i]):
            yield row(f'HB-304-M{d}-{length}',f'Hex Bolt M{d}x{length} SS304','A2-70',price,SOURCE,'ISO 4014/4017 indicative chart; confirm thread form')
        for code,name,price,standard in [('HN','Hex Nut',nuts[i],'ISO 4032 style 1'),('FW','Flat Washer',flat[i],'ISO 7089'),('SW','Spring Washer',spring[i],'DIN 127')]:
            yield row(f'{code}-304-M{d}',f'{name} M{d} SS304','A2' if code!='HN' else 'A2-70',price,SOURCE,standard+' indicative chart')
    for code,price,url in [('6204',271,'https://www.moglix.com/skf-deep-groove-ball-bearings-6204/mp/msnipispk5f'),('6204/D8',212,'https://www.moglix.com/skf-6204-d8-deep-groove-ball-bearing-20x47x14-mm/mp/msn2vl11bwreix'),('6204 N',271,'https://www.moglix.com/skf-6204-n-deep-groove-ball-bearing-20x47x14-mm/mp/msniou80k5f')]:
        yield row('SKF-'+code.replace('/','-').replace(' ','-'),f'SKF Bearing {code}','',price,url,'Advertised ex-GST price; verify exact bearing suffix')

    yield row('HB-316-M10-50','Hex Bolt M10x50 SS316','A4-80',60,SOURCE,'Indicative A4-80 price chart; confirm thread form')
    yield row('HN-316-M10','Hex Nut M10 SS316','A4-80',17,SOURCE,'Indicative A4-80 price chart')
    for code,price,slug in [('6205',285,'skf-6205-deep-groove-ball-bearing-25x52x15mm/mp/msnic9bdk5f'),('6206',408,'skf-6206-deep-groove-ball-bearing-30x62x16mm/mp/msnioolyk5f'),('6205-Z',314,'skf-6205-z-deep-groove-ball-bearing-25x52x15mm/mp/msnicbtsk5f'),('6205/C3',261,'skf-6205-c3-deep-groove-ball-bearing-25x52x15mm/mp/msnicd6mk5f'),('6204/C3',271,'skf-6204-c3-deep-groove-ball-bearing-20x47x14mm/mp/msniosp1k5f')]:
        yield row('SKF-'+code.replace('/','-'),f'SKF Bearing {code}','',price,'https://www.moglix.com/'+slug,'Advertised ex-GST price; verify exact bearing suffix')
    yield ('STD-WEB-TC-SOCKET-316-4','OTHER','TC Liner Socket Weld 4 inch 119x101.6mm SS316','SS316','piece',185,'Web budget reference; INR/pc; checked 2026-11-28; tax basis unconfirmed; socket-weld type only, not a substitute for butt-weld ASME BPE liner. https://spare.umapharmatechmachinery.com/product/tc-liner-4inch-tc119-x-101-6mm-ss316/')
