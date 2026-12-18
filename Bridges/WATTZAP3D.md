# WattzAp 3D — browser cycling simulator

Current Version: 3.4.0

WattzAp 3D is an experimental standalone browser
front end that can simulate rides anywhere in the world
using a GPX track, either solo or against AI racers.
It uses Three.js and Copernicus GLO-30 elevation data to render roads, hills, vegetation and procedural buildings. It is independent of the Wattzap frontend.

## Installation

Use Python 3.10 or later, a modern browser with WebGL
support and an internet connection for the Three.js CDN and initial terrain downloads. Keep these files together:

```text
index.html
riders.json                 # optional: named AI rider profiles
web_server.py
ble_bridge.py
trainer_test.py
copernicus_to_wattzap.py
routes/
    alpe_dhuez.gpx
    alpe_dhuez.dem.json     # optional matching Copernicus terrain
    local_loop.gpx          # GPX-only routes also work
```

Use the web-enabled versions of both bridges
(they accept `--web`);  The HTTP server
serves `index.html` from the scripts' directory. The supplied `web_server.py` serves `riders.json`, a route-list endpoint (`/api/routes`), and only `.gpx`/`.dem.json` files inside `routes/`. Other bridge files remain inaccessible via HTTP.

Create a Python virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install aiohttp bleak numpy rasterio requests
```

On Windows, use `py -3 -m venv .venv` and activate with `.venv\Scripts\activate.bat` in Command Prompt (or `.venv\Scripts\Activate.ps1` in PowerShell), then run the same pip commands. On Linux, install `evdev` if using a media remote for virtual gears. See the Bluetooth section below for pairing and input permissions. On Windows, pair the media remote in Windows Bluetooth settings first.

## Prepare a route

Choose a GPX track containing elevation data. This can
come from an existing ride or using mapping software.

Terrain surrounding the route is generated from the
Copernicus database using the following command:

```bash
python copernicus_to_wattzap.py "my_route.gpx"
```

This creates `my_route.dem.json`. Copy both `my_route.gpx` and `my_route.dem.json` into `routes/` to make the route available in the simulator.
Copernicus tiles are downloaded and cached in `.copernicus-cache/` in the working directory. Subsequent routes can reuse cached tiles. The default terrain margin is 350 m and sampling spacing is 20 m; the source DEM is approximately 30 m resolution, so finer sampling does not create new measured detail.

Optional example:

```bash
python copernicus_to_wattzap.py "my_route.gpx" --margin 500 --spacing 20
```

Use `--out` to choose the output filename and `--cache` to change the cache directory. Wider margins increase terrain size and preparation time. If a route exceeds the converter's grid limit, increase spacing or reduce the margin. If a cached tile is corrupt, remove that tile and retry.

### Server route library and automatic terrain

The web server creates a `routes/` directory next to `index.html` if needed. The **Route** dropdown discovers `.gpx` files in this directory automatically; no route index or restart is required when you add files. Choose a server route to load its GPX and, if present, the matching DEM with the same basename:

```text
routes/my_route.gpx
routes/my_route.dem.json
```

The simulator validates the DEM format and GPX origin before using it. If the DEM is missing, invalid, or incompatible, the ride still loads with **procedural terrain**. The settings panel displays which terrain source is being used. The existing road elevation smoothing, trainer control and racing engine are unchanged.

For quick experiments, use **Or load local GPX**. This opens a GPX directly from your computer and always uses procedural terrain. Browsers cannot automatically read adjacent local DEM files. If you want real Copernicus terrain, copy both files into `routes/` and choose the route from the server dropdown.

Troubleshooting: open `http://127.0.0.1:28774/api/routes` to check the discovered routes, or `http://127.0.0.1:28774/routes/my_route.gpx` to check an individual route. If `/api/routes` returns 404, replace the old `web_server.py` with the route-enabled version and restart the bridge.


## Optional ESA WorldCover landscape (experimental)

The terrain converter can embed **ESA WorldCover 2021 v200** land-cover classes
in the existing `.dem.json`. This currently affects **tree placement only**, not
ground colours, buildings, roadside grass or the elevation model.

```bash
python copernicus_to_wattzap.py "routes/alpe_dhuez.gpx" --worldcover
```

The command writes `routes/alpe_dhuez.dem.json` alongside the GPX as usual.
WorldCover's public 3° Cloud Optimized GeoTIFFs are read remotely using
GDAL HTTP range requests; you need an internet connection and a rasterio/GDAL
build with HTTPS support. It does **not** intentionally download whole tiles.
Alternatively, use previously downloaded WorldCover v200 tiles:

```bash
python copernicus_to_wattzap.py "routes/alpe_dhuez.gpx" --worldcover \
    --worldcover-dir /path/to/worldcover-tiles
```

The optional JSON fields are `landCoverSource` and `landCover`, where
`landCover` is a row-major array aligned with the existing DEM elevation grid.
WorldCover class **10** identifies mapped tree cover; other classes remain
open for tree placement. Existing slope, road, building and ground-clearance
checks still apply. The tree-density slider has been removed. The renderer
uses an internal cap of 20,000 trees, and the actual placed count depends on
route length, mapped forest area and terrain clearance. Tree cover is a
classification, not a tree-by-tree map.

**Stage 2:** The renderer also uses mapped classes for broad surface colours:
forest understory, grassland, cropland, shrubland, built-up areas, exposed ground,
snow/ice, water, wetlands and moss/lichen. Cropland has subtle repeatable colour
variation and faint row-like shading; grass cards are thinned in cropland and
suppressed over built-up, bare and water classes. This changes colours and
existing grass placement only; it does not add crop geometry, field boundaries,
hedgerows, new buildings, or a flat water surface. Older DEMs and GPX-only
routes retain the original procedural terrain colouring. No reconversion is
needed for DEMs that already contain valid WorldCover arrays.

Existing `.dem.json` files **without** `landCover` retain the original
procedural tree placement, as do locally loaded GPX-only routes. The file
format remains `wattzap-dem-v1`; there is no mandatory conversion. If a
WorldCover tile is unavailable, the converter reports an error instead of
silently generating incorrect data; omit `--worldcover` to create the
traditional elevation-only DEM.

Data attribution: © ESA WorldCover project 2021 / Contains modified Copernicus
Sentinel data (2021) processed by ESA WorldCover consortium.
See https://esa-worldcover.org/en/data-access.

## Test without hardware

```bash
python trainer_test.py --web --power-only 200
```

Open http://127.0.0.1:28774 in your browser. The simulator sends synthetic power, cadence, heart rate and virtual gears. Gradient control messages are printed in the terminal. Stop the simulator with Ctrl+C before starting the real bridge.

## Ride with a smart trainer

Scan and configure the BLE devices first, if not already configured:

```bash
python ble_bridge.py --scan
python ble_bridge.py --configure
```

For a normal cassette:

```bash
python ble_bridge.py --web
```

For a single cog such as the Zwift Cog use virtual gears and 50% trainer difficulty:

```bash
python ble_bridge.py --web --virtual-gears --gradient-scale 0.5
```

Open http://127.0.0.1:28774. Do not open the HTML directly as a local file: the browser requires the bridge's `/ws` WebSocket endpoint. In web mode the bridge serves HTTP and WebSocket rather than connecting to the Java application's TCP port. The desktop application need not be running. The ANT+ bridge remains a desktop TCP bridge in this documented version.

## Using the simulator

1. Choose a route in the **Route** dropdown (the matching `.dem.json` loads automatically), or load a local GPX for procedural terrain.
2. Confirm the terrain status, WebSocket connection and incoming power telemetry.
3. Enter rider weight (75 kg default; 10 kg is added for bicycle and equipment).
4. Optionally choose a start position and camera (rider, chase or overview).
5. For a solo ride, pedal to advance along the route. Pause/Resume controls progression; Restart returns to the beginning. Changing the start position or restarting resets the ride recording.
6. Use Save ride GPX to export recorded ride data, including available power, cadence and heart rate. Compatibility of custom GPX extensions varies by application.

The bottom odometer displays route distance, speed, gradient, elevation, power, cadence and the route elevation profile. Power and distance use the same large font. The left panel can be collapsed with the minus button.

The renderer caps trees at 20,000, with no density slider. Actual placement depends on route length, available space, terrain slope and, when provided, ESA WorldCover tree-cover classification. Houses and chalets are procedural, not actual mapped buildings; chalets become less frequent above 1,500 m. Terrain is based on the DEM, with smoothed road geometry and detailed roadside mesh.

## Racing against AI

Select **Race** in the Session menu, set your FTP, the opponents’ FTP spread (±% of yours), and the number of riders (up to 11 including you). Click **New race**, then **Resume** once trainer power is available. Race speed follows the same route and trainer telemetry as solo riding. Coloured dots on the elevation profile show rider positions; **Save race JSON** exports results, attacks and race events.

AI opponents have different racing personalities:

- **Steady:** maintains a consistent effort rather than attacking.
- **Passive:** conserves energy and benefits from drafting.
- **Chaser:** reacts to attacks and tries to bridge gaps to riders ahead.
- **Aggressive:** attacks frequently, especially near the finish.
- **Opportunist:** looks for openings on climbs and late in the race.
- **Smart:** balances chasing, attacking and conserving energy according to race conditions.

Riders use **drafting**, a finite **W′ (Critical Power) anaerobic energy reserve**, recovery and fatigue. They can attack, bridge to a breakaway, cooperate and sprint for the line. The peloton alternates between **relaxed, normal and racing** tempo periods: during relaxed phases the bunch backs off and riders can recover, while committed attackers may keep pushing. Short **DS race-radio** notifications report significant moves and changes of pace. Roadside distance-to-go signs and a finish banner mark the closing kilometres.

The racing model was tuned and evaluated through **Monte Carlo simulations involving thousands of simulated racers**, comparing tactics and outcomes across repeated races. It remains experimental; real-trainer races are being used to assess realism and balance.

## Rider avatars (`riders.json`)

WattzAp 3D can load **named AI rider profiles** automatically from an optional `riders.json` file in the same directory as `index.html`. The browser requests `./riders.json` at startup. The settings panel displays the loading result (for example, **Riders: 10 loaded from riders.json**). There is no manual file picker. If the file is absent, unavailable or invalid, the original default AI riders remain available.

Profiles configure the **appearance and names** of AI opponents in both the visual bunch preview and races. All cyclists share a lightweight, gender-neutral 3D model. Supported hairstyles are `short`, `bun` (a small hair bun behind the helmet) and `ponytail`. The white jersey sleeve cuffs have also been made narrower.

Example `riders.json`:

```json
{
  "riders": [
    {
      "id": "rider-1",
      "name": "Maya Laurent",
      "hairStyle": "ponytail",
      "hairColor": "#583B2C",
      "skinColor": "#E1AC87",
      "jerseyColor": "#28A1DD",
      "shortsColor": "#20232A",
      "helmetColor": "#EDEDED",
      "bikeFrameColor": "#D52C38"
    },
    {
      "id": "rider-2",
      "name": "Sofia Rossi",
      "hairStyle": "bun",
      "jerseyColor": "#6ADB85",
      "bikeFrameColor": "#31A36B"
    }
  ]
}
```

All colour values use six-digit hexadecimal notation (`#RRGGBB`). Missing or invalid optional appearance properties fall back to defaults. Profiles are assigned to AI riders **in array order**; the current interface supports up to ten AI opponents, with defaults filling any remaining slots. Profiles beyond the first ten are not currently used.

Full rider names appear in race results, while DS radio uses the rider's first name (normally the first word of `name`). An optional `firstName` property can override this. `style`, `ftpWatts`, `weightKg` and `wattsPerKg` may be included as placeholders for future developments, but **do not currently change AI strategies, power or physics**. Race FTP and FTP spread are still controlled by the race settings.

To use automatic loading, place `riders.json` beside `index.html`, then restart or reload the browser page. `web_server.py` uses an explicit allowlist; ensure its static handler permits `riders.json` alongside `index.html`, `app.js` and `style.css`. A missing allowlist entry produces HTTP 404 even when the file exists. Verify loading directly at `http://127.0.0.1:28774/riders.json`. Do not remove the allowlist or expose arbitrary files from the bridge directory.

## Physics and trainer control

Virtual road speed is calculated from fresh power telemetry, rider and bicycle mass, gradient, rolling resistance and aerodynamic drag. It does not use trainer flywheel speed. The browser caps uphill gradient at 15% for physics and trainer control; the displayed route gradient and geometry retain the actual route profile. Bridge gradient scaling is applied separately to trainer load. Browser mode currently focuses on GPX rides, not desktop video synchronisation or structured ERG workouts.

## Network access and troubleshooting

- If the page does not load, check that the web-enabled bridge is running and that `index.html` is alongside it. If the route dropdown fails, check `/api/routes` and that the route-enabled `web_server.py` is installed.
- If rider profiles show defaults or HTTP 404, check the exact filename `riders.json`, its location beside `index.html`, and the `web_server.py` static-file allowlist. The configuration is loaded automatically when the page starts.
- If the page loads but does not move, check WebSocket status and fresh power telemetry. Close other apps connected to the trainer if control cannot be acquired.
- If the 3D view is blank, check WebGL and internet access to the Three.js CDN.
- If rendering is slow, GPU utilisation matters as well as CPU utilisation; tree count has a fixed internal cap of 20,000.
- For a second computer on a trusted LAN, use `--web-host 0.0.0.0` and browse to the bridge computer's LAN IP on port 28774. `--web-port` changes the port. Allow the port through the firewall only on trusted networks. There is no authentication; never expose this service to the internet. Use one controlling browser at a time.

**Safety:** Start at low resistance. Stop pedalling and disconnect the trainer if resistance behaves unexpectedly. The web transport does not implement a trainer-neutralisation watchdog on browser disconnect; do not assume closing the browser resets resistance.

