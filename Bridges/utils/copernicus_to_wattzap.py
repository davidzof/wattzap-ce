#!/usr/bin/env python3
"""
Wattzap Copernicus Downloader
SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0

Licensed under the PolyForm Noncommercial License 1.0.0.
Commercial use requires separate written permission
from the copyright holder.

https://polyformproject.org/licenses/noncommercial/1.0.0/

Download public Copernicus GLO-30 COG tiles and produce a Wattzap terrain JSON.
Usage: python copernicus_to_wattzap.py route.gpx --out route.dem.json
       python copernicus_to_wattzap.py route.gpx --no-worldcover
WorldCover land-cover classes and OSM building footprints are included by default.
       python copernicus_to_wattzap.py route.gpx --no-osm-buildings
Dependencies: pip install numpy rasterio requests
"""
import argparse, json, math, re, xml.etree.ElementTree as ET
from pathlib import Path
import numpy as np
import rasterio
from rasterio.warp import transform, reproject, Resampling
from rasterio.transform import from_origin
import requests

# ESA WorldCover 2021 v200, categorical 10-m land cover. The public COGs
# support HTTP range reads via GDAL /vsicurl; avoid downloading whole 3° tiles.
WORLDCOVER_URL = ('https://esa-worldcover.s3.eu-central-1.amazonaws.com/'
                  'v200/2021/map/ESA_WorldCover_10m_2021_v200_{}_Map.tif')
WORLDCOVER_CLASSES = {10, 20, 30, 40, 50, 60, 70, 80, 90, 95, 100}


def worldcover_grid(lat0, lon0, xmin, zmin, spacing, nx, nz, cache_dir=None):
    """Resample WorldCover onto the DEM's x/z grid, using nearest neighbours.

    z grows southward and x grows eastward. The destination transform places
    each categorical pixel centre at the identical location as its DEM sample.
    0 denotes uncovered / missing data (never silently classify as forest).
    """
    earth = 6371000.0
    cos0 = math.cos(math.radians(lat0))
    dlon = spacing / (earth * cos0) * 180 / math.pi
    dlat = spacing / earth * 180 / math.pi
    left = lon0 + xmin / (earth * cos0) * 180 / math.pi
    top = lat0 - zmin / earth * 180 / math.pi
    # Rasterio's top-left transform is at a pixel *edge*, not at its centre.
    dst_transform = from_origin(left - dlon / 2, top + dlat / 2, dlon, dlat)
    right = left + (nx - 1) * dlon
    bottom = top - (nz - 1) * dlat
    cover = np.zeros((nz, nx), dtype=np.uint8)
    local = Path(cache_dir) if cache_dir else None
    if local and not local.is_dir():
        raise ValueError(f'WorldCover directory not found: {local}')

    # Floors to the enclosing 3° tile origin, also across 0° and negatives.
    for lat in range(math.floor(bottom / 3) * 3, math.floor(top / 3) * 3 + 1, 3):
        for lon in range(math.floor(left / 3) * 3, math.floor(right / 3) * 3 + 1, 3):
            tile = f"{'N' if lat >= 0 else 'S'}{abs(lat):02d}{'E' if lon >= 0 else 'W'}{abs(lon):03d}"
            filename = f'ESA_WorldCover_10m_2021_v200_{tile}_Map.tif'
            path = str(local / filename) if local else '/vsicurl/' + WORLDCOVER_URL.format(tile)
            print('Reading WorldCover', tile, '(local)' if local else '(remote COG)', flush=True)
            try:
                with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR',
                                  CPL_VSIL_CURL_ALLOWED_EXTENSIONS='.tif',
                                  GDAL_HTTP_MAX_RETRY='2', GDAL_HTTP_RETRY_DELAY='1'):
                    with rasterio.open(path) as dataset:
                        if dataset.crs is None:
                            raise ValueError(f'WorldCover tile {tile} has no CRS')
                        reproject(
                            source=rasterio.band(dataset, 1),
                            destination=cover,
                            src_nodata=dataset.nodata if dataset.nodata is not None else 0,
                            dst_transform=dst_transform,
                            dst_crs='EPSG:4326',
                            dst_nodata=0,
                            init_dest_nodata=False,
                            resampling=Resampling.nearest,
                            num_threads=2,
                        )
            except Exception as exc:
                raise RuntimeError(f'Unable to read WorldCover tile {tile}: {exc}. '
                                   'Check internet/GDAL HTTPS support, or use '
                                   '--worldcover-dir with local WorldCover GeoTIFFs.') from exc
    unknown = set(np.unique(cover).tolist()) - WORLDCOVER_CLASSES
    if unknown:
        raise ValueError(f'Unexpected WorldCover values: {sorted(unknown)}')
    if not np.any(cover):
        raise ValueError('WorldCover returned no classified pixels for this route')
    return cover



# OSM buildings are optional additional metadata in the unchanged DEM v1 format.
# An empty array means OSM was checked and no buildings were found: do NOT fall
# back to procedural houses in that case.
OVERPASS_ENDPOINTS = (
    'https://overpass.kumi.systems/api/interpreter',
    'https://overpass-api.de/api/interpreter',
)


def osm_buildings(lat0, lon0, latmin, lonmin, latmax, lonmax, cache):
    """Fetch OSM footprints using Overpass `out geom`, cache response for reruns."""
    import hashlib
    query = ('[out:json][timeout:120];'
             f'(way["building"]({latmin:.7f},{lonmin:.7f},{latmax:.7f},{lonmax:.7f});'
             f'relation["building"]({latmin:.7f},{lonmin:.7f},{latmax:.7f},{lonmax:.7f}););'
             'out geom;')
    key=hashlib.sha256(query.encode('utf-8')).hexdigest()[:20]
    path=cache/f'osm-buildings-{key}.json'
    if path.exists():
        print('Reading cached OSM buildings',path,flush=True)
        data=json.loads(path.read_text(encoding='utf-8'))
    else:
        data=None;error=None
        for endpoint in OVERPASS_ENDPOINTS:
            try:
                print('Querying OSM buildings',endpoint,flush=True)
                response=requests.post(endpoint,data={'data':query},timeout=150,
                    headers={'User-Agent':'Wattzap3D-route-converter/1.0 (OpenStreetMap buildings)'})
                response.raise_for_status()
                data=response.json()
                if 'elements' not in data: raise ValueError('Missing elements in Overpass response')
                # Only cache a complete, parseable response (including a genuine empty set).
                tmp=path.with_suffix('.tmp')
                tmp.write_text(json.dumps(data,separators=(',',':')),encoding='utf-8')
                tmp.replace(path)
                break
            except (requests.RequestException,ValueError) as exc:
                error=exc
        if data is None:
            raise RuntimeError(f'Unable to retrieve OSM buildings: {error}. '
                               'Retry later or use --no-osm-buildings for an offline DEM.')
    R=6371000.0;cos0=math.cos(math.radians(lat0))
    def project(geo):
        return [round((geo['lon']-lon0)*math.pi/180*R*cos0,2),
                round(-(geo['lat']-lat0)*math.pi/180*R,2)]
    def polygon(geo):
        if not isinstance(geo,list) or len(geo)<4:return None
        try: pts=[project(g) for g in geo]
        except (KeyError,TypeError,ValueError):return None
        if pts[0]==pts[-1]:pts.pop()
        dedup=[]
        for pt in pts:
            if not dedup or pt!=dedup[-1]: dedup.append(pt)
        if len(dedup)<3:return None
        # Drop duplicate and insignificant intermediate vertices, keep shapes.
        changed=True
        while changed and len(dedup)>3:
            changed=False;out=[];n=len(dedup)
            for i,b in enumerate(dedup):
                a=dedup[(i-1)%n];c=dedup[(i+1)%n]
                ax,az=b[0]-a[0],b[1]-a[1];cx,cz=c[0]-b[0],c[1]-b[1]
                if abs(ax*cz-az*cx)<0.12 and ax*cx+az*cz>=0:
                    changed=True
                else:out.append(b)
            dedup=out
        if len(dedup)>100:return None
        twice=sum(dedup[i][0]*dedup[(i+1)%len(dedup)][1]
                  -dedup[(i+1)%len(dedup)][0]*dedup[i][1] for i in range(len(dedup)))
        if abs(twice)<6:return None # minimum ~3m²
        return dedup
    def metres(s):
        if not isinstance(s,(str,int,float)):return None
        m=re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*(?:m|metres?|meters?)?\s*',str(s))
        return float(m.group(1)) if m else None
    def convert(tags,geo,uid):
        pts=polygon(geo)
        if pts is None:return None
        kind=tags.get('building','yes')
        amenity=tags.get('amenity','')
        if kind in ('no','roof','construction','proposed'):return None
        if kind=='yes' and amenity=='place_of_worship':
            kind='church'
        if kind=='yes' and tags.get('building:use') in ('agricultural','farm'):
            kind='farm_auxiliary'
        h=metres(tags.get('height'))
        levels=metres(tags.get('building:levels'))
        if h is None and levels is not None:h=levels*3.0
        small=kind in ('garage','garages','shed','hut','greenhouse','service','cabin')
        agriculture=kind in ('barn','farm_auxiliary','stable','cowshed','farm')
        large=kind in ('industrial','warehouse','commercial','retail','supermarket','office')
        worship=kind in ('church','chapel','cathedral')
        if h is None:
            if small:h=3.0
            elif agriculture or large:h=6.0
            elif worship:h=10.0 if kind=='church' else 8.0
            elif kind in ('apartments','hotel','dormitory'):h=8.5
            else:h=6.0
        h=round(max(2.0,min(h,65.0)),1)
        roof=tags.get('roof:shape','')
        if roof not in ('flat','gabled','hipped','pyramidal','skillion','half-hipped','dome','cone'):roof=''
        if not roof:
            if worship:roof='gabled'
            else:roof='flat' if large else 'gabled'
        return {'id':uid,'type':kind[:48],'height':h,'roof':roof,'polygon':pts}
    elements=data.get('elements',[])
    relation_member_ways={m['ref'] for el in elements if el.get('type')=='relation'
         for m in el.get('members',[]) if m.get('type')=='way' and m.get('role')=='outer' and 'ref' in m}
    buildings=[]
    for el in elements:
        kind=el.get('type');tags=el.get('tags',{})
        if kind=='way':
            if el.get('id') in relation_member_ways:continue
            v=convert(tags,el.get('geometry'),f"w{el['id']}")
            if v:buildings.append(v)
        elif kind=='relation':
            for member in el.get('members',[]):
                if member.get('type')=='way' and member.get('role')=='outer':
                    v=convert(tags,member.get('geometry'),f"r{el['id']}-{member['ref']}")
                    if v:buildings.append(v)
    if len(buildings)>30000:raise ValueError('OSM query contains over 30,000 buildings; reduce --margin')
    print(f'OSM: {len(buildings):,} building footprints',flush=True)
    return buildings


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('gpx'); ap.add_argument('--out'); ap.add_argument('--margin',type=float,default=350);ap.add_argument('--spacing',type=float,default=20);ap.add_argument('--cache',default='.copernicus-cache')
    cover_group=ap.add_mutually_exclusive_group()
    cover_group.add_argument('--worldcover',dest='worldcover',action='store_true',
                             help='Include ESA WorldCover land cover (default)')
    cover_group.add_argument('--no-worldcover',dest='worldcover',action='store_false',
                             help='Generate elevation-only DEM without WorldCover (offline fallback)')
    ap.set_defaults(worldcover=True)
    ap.add_argument('--worldcover-dir',help='Directory containing downloaded WorldCover v200 GeoTIFF tiles (optional)')
    ap.add_argument('--no-osm-buildings',action='store_true',help='Skip OSM building download (old procedural buildings fallback)')
    a=ap.parse_args(); root=ET.parse(a.gpx).getroot(); pts=[]
    for e in root.iter():
        if e.tag.split('}')[-1] in ('trkpt','rtept'):
            pts.append((float(e.attrib['lat']),float(e.attrib['lon'])))
    if len(pts)<2: raise ValueError('GPX needs at least two points')
    lat0,lon0=pts[0]; R=6371000; cos0=math.cos(math.radians(lat0))
    coords=[((lon-lon0)*math.pi/180*R*cos0,-(lat-lat0)*math.pi/180*R) for lat,lon in pts]
    xmin=min(x for x,z in coords)-a.margin;xmax=max(x for x,z in coords)+a.margin
    zmin=min(z for x,z in coords)-a.margin;zmax=max(z for x,z in coords)+a.margin
    # Global geographic bounds of the projected GPX rectangle
    latmin=lat0-zmax/R*180/math.pi;latmax=lat0-zmin/R*180/math.pi
    lonmin=lon0+xmin/(R*cos0)*180/math.pi;lonmax=lon0+xmax/(R*cos0)*180/math.pi
    cache=Path(a.cache);cache.mkdir(exist_ok=True)
    tiles=[]
    for lat in range(math.floor(latmin),math.floor(latmax)+1):
      for lon in range(math.floor(lonmin),math.floor(lonmax)+1):
        ns=('N' if lat>=0 else 'S')+f'{abs(lat):02d}_00';ew=('E' if lon>=0 else 'W')+f'{abs(lon):03d}_00'
        name=f'Copernicus_DSM_COG_10_{ns}_{ew}_DEM';url=f'https://copernicus-dem-30m.s3.amazonaws.com/{name}/{name}.tif'
        dest=cache/(name+'.tif')
        if not dest.exists():
          print('Downloading',url,flush=True)
          r=requests.get(url,timeout=180,stream=True);r.raise_for_status()
          with dest.open('wb') as f:
            for chunk in r.iter_content(1024*1024):f.write(chunk)
        tiles.append(rasterio.open(dest))
    nx=math.ceil((xmax-xmin)/a.spacing)+1;nz=math.ceil((zmax-zmin)/a.spacing)+1
    if nx*nz>2_000_000: raise ValueError('Terrain too large; increase --spacing or reduce --margin')
    values=np.full((nz,nx),np.nan,dtype=np.float32)
    for iz in range(nz):
      z=zmin+iz*a.spacing;lat=lat0-z/R*180/math.pi
      for ix in range(nx):
        x=xmin+ix*a.spacing;lon=lon0+x/(R*cos0)*180/math.pi
        for ds in tiles:
          if ds.bounds.left<=lon<=ds.bounds.right and ds.bounds.bottom<=lat<=ds.bounds.top:
            val=next(ds.sample([(lon,lat)],masked=True))[0]
            if not np.ma.is_masked(val) and math.isfinite(float(val)):
              values[iz,ix]=float(val);break
    for ds in tiles:ds.close()
    if not np.isfinite(values).all():raise ValueError('DEM has missing values; route may cross an unavailable tile')
    result={'format':'wattzap-dem-v1','source':'Copernicus GLO-30',
            'origin':[lat0,lon0],'x0':xmin,'z0':zmin,'spacing':a.spacing,
            'nx':nx,'nz':nz,'heights':values.flatten().round(2).tolist()}
    if a.worldcover:
        cover=worldcover_grid(lat0,lon0,xmin,zmin,a.spacing,nx,nz,a.worldcover_dir)
        result['landCoverSource']='ESA WorldCover 2021 v200'
        result['landCover']=cover.ravel().tolist()
        forest_cells=int(np.count_nonzero(cover==10))
        print(f'WorldCover: {forest_cells:,} tree-cover cells of {cover.size:,} '
              f'({100*forest_cells/cover.size:.1f}%)')
    if not a.no_osm_buildings:
        result['buildingSource']='OpenStreetMap contributors (Overpass API)'
        result['buildings']=osm_buildings(lat0,lon0,latmin,lonmin,latmax,lonmax,cache)
    out=Path(a.out or Path(a.gpx).with_suffix('.dem.json'))
    out.write_text(json.dumps(result,separators=(',',':')))
    print('Saved',out,'grid',nx,'x',nz,'size',round(out.stat().st_size/1e6,1),'MB')
if __name__=='__main__':main()
