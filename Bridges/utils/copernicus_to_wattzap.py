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
Dependencies: pip install numpy rasterio requests
"""
import argparse, json, math, re, xml.etree.ElementTree as ET
from pathlib import Path
import numpy as np
import rasterio
from rasterio.warp import transform
import requests

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('gpx'); ap.add_argument('--out'); ap.add_argument('--margin',type=float,default=350);ap.add_argument('--spacing',type=float,default=20);ap.add_argument('--cache',default='.copernicus-cache')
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
    out=Path(a.out or Path(a.gpx).with_suffix('.dem.json'))
    out.write_text(json.dumps({'format':'wattzap-dem-v1','source':'Copernicus GLO-30','origin':[lat0,lon0],'x0':xmin,'z0':zmin,'spacing':a.spacing,'nx':nx,'nz':nz,'heights':values.flatten().round(2).tolist()},separators=(',',':')))
    print('Saved',out,'grid',nx,'x',nz,'size',round(out.stat().st_size/1e6,1),'MB')
if __name__=='__main__':main()
