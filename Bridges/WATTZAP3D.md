# WattzAp 3D — browser cycling simulator

Current Version: 3.2.0

WattzAp 3D is an experimental standalone browser
front end that can simulate rides anywhere in the world
using a GPX track, either solo or against AI racers.
It uses Three.js and Copernicus GLO-30 elevation data to render roads, hills, vegetation and procedural buildings. It is independent of the Wattzap frontend.

## Installation

Use Python 3.10 or later, a modern browser with WebGL
support and an internet connection for the Three.js CDN and initial terrain downloads. Keep these files together:

```text
index.html
web_server.py
ble_bridge.py
trainer_test.py
copernicus_to_wattzap.py
```

Use the web-enabled versions of both bridges
(they accept `--web`);  The HTTP server
serves `index.html` from the scripts' directory.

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

This creates `my_route.dem.json`.
Copernicus tiles are downloaded and cached in `.copernicus-cache/` in the working directory. Subsequent routes can reuse cached tiles. The default terrain margin is 350 m and sampling spacing is 20 m; the source DEM is approximately 30 m resolution, so finer sampling does not create new measured detail.

Optional example:

```bash
python copernicus_to_wattzap.py "my_route.gpx" --margin 500 --spacing 20
```

Use `--out` to choose the output filename and `--cache` to change the cache directory. Wider margins increase terrain size and preparation time. If a route exceeds the converter's grid limit, increase spacing or reduce the margin. If a cached tile is corrupt, remove that tile and retry.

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

1. Select the GPX route and its matching `.dem.json` terrain file in the left panel.
2. Confirm that WebSocket is connected and power telemetry is arriving.
3. Enter rider weight (75 kg default; 10 kg is added for bicycle and equipment).
4. Optionally choose a start position and camera (rider, chase or overview).
5. For a solo ride, pedal to advance along the route. Pause/Resume controls progression; Restart returns to the beginning. Changing the start position or restarting resets the ride recording.
6. Use Save ride GPX to export recorded ride data, including available power, cadence and heart rate. Compatibility of custom GPX extensions varies by application.

The bottom odometer displays route distance, speed, gradient, elevation, power, cadence and the route elevation profile. Power and distance use the same large font. The left panel can be collapsed with the minus button.

Tree density defaults to a target of 20,000 trees, adjustable from 0 to 40,000 in steps of 5,000. Actual placement depends on altitude, terrain and available space. Houses and chalets are procedural, not actual mapped buildings; chalets become less frequent above 1,500 m. Terrain is based on the DEM, with smoothed road geometry and detailed roadside mesh.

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

## Physics and trainer control

Virtual road speed is calculated from fresh power telemetry, rider and bicycle mass, gradient, rolling resistance and aerodynamic drag. It does not use trainer flywheel speed. The browser caps uphill gradient at 15% for physics and trainer control; the displayed route gradient and geometry retain the actual route profile. Bridge gradient scaling is applied separately to trainer load. Browser mode currently focuses on GPX rides, not desktop video synchronisation or structured ERG workouts.

## Network access and troubleshooting

- If the page does not load, check that the web-enabled bridge is running and that `index.html` is alongside it.
- If the page loads but does not move, check WebSocket status and fresh power telemetry. Close other apps connected to the trainer if control cannot be acquired.
- If the 3D view is blank, check WebGL and internet access to the Three.js CDN.
- If rendering is slow, reduce tree density; GPU utilisation matters as well as CPU utilisation.
- For a second computer on a trusted LAN, use `--web-host 0.0.0.0` and browse to the bridge computer's LAN IP on port 28774. `--web-port` changes the port. Allow the port through the firewall only on trusted networks. There is no authentication; never expose this service to the internet. Use one controlling browser at a time.

**Safety:** Start at low resistance. Stop pedalling and disconnect the trainer if resistance behaves unexpectedly. The web transport does not implement a trainer-neutralisation watchdog on browser disconnect; do not assume closing the browser resets resistance.

