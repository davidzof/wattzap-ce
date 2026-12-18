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
WorldCover land-cover classes are included by default.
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
    out=Path(a.out or Path(a.gpx).with_suffix('.dem.json'))
    out.write_text(json.dumps(result,separators=(',',':')))
    print('Saved',out,'grid',nx,'x',nz,'size',round(out.stat().st_size/1e6,1),'MB')
if __name__=='__main__':main()
