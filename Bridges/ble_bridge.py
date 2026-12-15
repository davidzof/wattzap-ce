#!/usr/bin/env python3
"""
Wattzap Hardware Bridge

SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0

Licensed under the PolyForm Noncommercial License 1.0.0.
Commercial use requires separate written permission
from the copyright holder.

https://polyformproject.org/licenses/noncommercial/1.0.0/
"""
import argparse, asyncio, json, logging, socket, struct, sys, threading, time
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path
from web_server import WebServer

try:
    from bleak import BleakClient, BleakScanner
except ImportError:
    print("Install Bleak with: pip install bleak", file=sys.stderr)
    raise SystemExit(2)

try:
    from evdev import InputDevice, list_devices, ecodes
except ImportError:
    InputDevice=None
    list_devices=None
    ecodes=None

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent

HOST="127.0.0.1"; PORT=28773
CONFIG=Path.home()/".wattzap-ble-bridge.json"

HR_SVC="0000180d-0000-1000-8000-00805f9b34fb"
CSC_SVC="00001816-0000-1000-8000-00805f9b34fb"
FTMS_SVC="00001826-0000-1000-8000-00805f9b34fb"
HR_CHAR="00002a37-0000-1000-8000-00805f9b34fb"
CSC_CHAR="00002a5b-0000-1000-8000-00805f9b34fb"
FTMS_DATA="00002ad2-0000-1000-8000-00805f9b34fb"
FTMS_FEATURE="00002acc-0000-1000-8000-00805f9b34fb"
FTMS_CONTROL="00002ad9-0000-1000-8000-00805f9b34fb"
FTMS_STATUS="00002ada-0000-1000-8000-00805f9b34fb"
FTMS_RESISTANCE_RANGE="00002ad6-0000-1000-8000-00805f9b34fb"
HID_SVC="00001812-0000-1000-8000-00805f9b34fb"
HID_REPORT="00002a4d-0000-1000-8000-00805f9b34fb"

FTMS_REQUEST_CONTROL=0x00
FTMS_START_RESUME=0x07
FTMS_SET_TARGET_RESISTANCE=0x04
FTMS_SET_TARGET_POWER=0x05
FTMS_SET_SIMULATION=0x11
FTMS_SPIN_DOWN_CONTROL=0x13
FTMS_RESPONSE_CODE=0x80
FTMS_STATUS_SPIN_DOWN=0x14
FTMS_SPIN_DOWN_START=0x01
FTMS_SPIN_DOWN_REQUESTED=0x01
FTMS_SPIN_DOWN_SUCCESS=0x02
FTMS_SPIN_DOWN_ERROR=0x03
FTMS_SPIN_DOWN_STOP_PEDALING=0x04
FTMS_SUCCESS=0x01

# Neutral simulation values. Gradient is supplied by WattzAp.
SIM_WIND_SPEED_MS=0.0
SIM_CRR=0.004
SIM_WIND_RESISTANCE=0.51

# Virtual gears driven by a BLE HID/media controller.
MIN_VIRTUAL_GEAR=1
MAX_VIRTUAL_GEAR=24
DEFAULT_VIRTUAL_GEAR=12

# At 0% gradient, the 24 gears occupy the middle 60% of the trainer's
# advertised resistance range. This deliberately leaves headroom for hills
# and descents. Each 1% gradient shifts resistance by 2% of the full range.
GEAR_RESISTANCE_LOW=0.20
GEAR_RESISTANCE_HIGH=0.80
GRADIENT_RESISTANCE_PER_PERCENT=0.02
DEFAULT_GRADIENT_SCALE=1.0
CALIBRATION_WARNING_DAYS=30
CSC_CADENCE_TIMEOUT_SECONDS=3.0

# Shared discovery reduces the number of Windows BLE scans when multiple
# sensors are configured. Connection setup remains serialised for BlueZ.
BLE_MANAGER=None
SCAN_SECONDS=10.0
SCAN_CACHE_SECONDS=30.0
SCAN_FAILURE_COOLDOWN=8.0
CONNECT_TIMEOUT=30.0
RETRY_DELAYS=(5, 10, 20, 30)


class BLEConnectionManager:
    def __init__(self):
        self.scan_lock=asyncio.Lock()
        self.connect_lock=asyncio.Lock()
        self.devices={}
        self.scanned_at=0.0
        self.next_scan_at=0.0

    async def discover(self, force=False):
        async with self.scan_lock:
            now=time.monotonic()
            if not force and self.devices and now-self.scanned_at<SCAN_CACHE_SECONDS:
                return self.devices
            if now<self.next_scan_at:
                delay=self.next_scan_at-now
                print(f"[BLE] Scan cooldown {delay:.1f}s", flush=True)
                await asyncio.sleep(delay)
            print(f"[BLE] Shared discovery ({SCAN_SECONDS:g}s)...", flush=True)
            try:
                devices=await BleakScanner.discover(timeout=SCAN_SECONDS)
            except Exception:
                self.next_scan_at=time.monotonic()+SCAN_FAILURE_COOLDOWN
                raise
            self.devices={d.address.upper():d for d in devices}
            self.scanned_at=time.monotonic()
            # After an unsuccessful lookup, don't continuously restart scanning.
            self.next_scan_at=self.scanned_at+SCAN_FAILURE_COOLDOWN
            print(f"[BLE] Discovery found {len(devices)} devices", flush=True)
            return self.devices

    async def get_device(self, addr):
        key=addr.upper()
        devices=await self.discover()
        device=devices.get(key)
        if device is None:
            # A device may have been asleep during the shared scan. Request a
            # fresh scan next time, subject to the global cooldown.
            self.scanned_at=0.0
            raise RuntimeError(f"BLE device {addr} not found during discovery")
        return device

    def invalidate(self, addr):
        self.devices.pop(addr.upper(),None)
        # Force a fresh scan on the next retry, but respect scan cooldown.
        self.scanned_at=0.0


async def connect_ble(addr, on_disconnect=None):
    global BLE_MANAGER
    if BLE_MANAGER is None:
        BLE_MANAGER=BLEConnectionManager()

    manager=BLE_MANAGER
    device=await manager.get_device(addr)
    print(f"[BLE] Found {device.name or 'Unknown'} ({addr})", flush=True)
    async with manager.connect_lock:
        print(f"[BLE] Connecting {addr}...", flush=True)
        client=BleakClient(device, timeout=20.0,
                           disconnected_callback=on_disconnect)
        try:
            await asyncio.wait_for(client.connect(),timeout=CONNECT_TIMEOUT)
        except BaseException as e:
            manager.invalidate(addr)
            print(f"[BLE] Connection failed {addr}: {type(e).__name__}: {e}",
                  flush=True)
            # Do not let a stuck WinRT cleanup block every other BLE device.
            try:
                await asyncio.wait_for(client.disconnect(),timeout=3.0)
            except Exception as cleanup_error:
                print(f"[BLE] Disconnect cleanup: {cleanup_error!r}",flush=True)
            raise
        print(f"[BLE] Connected {addr}",flush=True)
        return client


def reconnect_delay(failures):
    return RETRY_DELAYS[min(failures-1,len(RETRY_DELAYS)-1)]


# Fitness Machine Feature characteristic: Target Setting Features bits.
FTMS_TARGET_FEATURES = {
    0: "Speed target",
    1: "Inclination target",
    2: "Resistance target",
    3: "Power target",
    4: "Heart-rate target",
    5: "Targeted expended energy",
    6: "Targeted step count",
    7: "Targeted stride count",
    8: "Targeted distance",
    9: "Targeted training time",
    10: "Targeted time in 2 HR zones",
    11: "Targeted time in 3 HR zones",
    12: "Targeted time in 5 HR zones",
    13: "Indoor bike simulation parameters",
    14: "Wheel circumference",
    15: "Spin-down control",
    16: "Target cadence",
}

def print_ftms_features(data):
    b=bytes(data)
    if len(b)<8:
        print(f"[FTMS] invalid Fitness Machine Feature value: {b.hex()}")
        return None,None

    machine_features,target_features=struct.unpack_from("<II",b,0)
    print(f"[FTMS] Fitness Machine Features: 0x{machine_features:08x}")
    print(f"[FTMS] Target Setting Features:  0x{target_features:08x}")

    supported=[name for bit,name in FTMS_TARGET_FEATURES.items()
               if target_features & (1<<bit)]
    if supported:
        print("[FTMS] supported control features:")
        for name in supported:
            print(f"  - {name}")
    else:
        print("[FTMS] no target-setting features advertised")

    print("[FTMS] controls relevant to WattzAp:")
    print("  resistance target (0x04): "
          + ("yes" if target_features & (1<<2) else "no"))
    print("  power target      (0x05): "
          + ("yes" if target_features & (1<<3) else "no"))
    print("  simulation params (0x11): "
          + ("yes" if target_features & (1<<13) else "no"))
    print("  spin-down control  (0x13): "
          + ("yes" if target_features & (1<<15) else "no"))
    return machine_features,target_features

class WattzAp:
    def __init__(self, host, port):
        self.host=host; self.port=port; self.sock=None; self.reader=None; self.last=0
        self.lock=threading.Lock()

    def connect(self):
        with self.lock:
            if self.sock: return True
            if time.monotonic()-self.last < 2: return False
            self.last=time.monotonic()
            try:
                sock=socket.create_connection((self.host,self.port),timeout=2)
                sock.settimeout(None)
                self.sock=sock
                self.reader=sock.makefile("r",encoding="utf-8")
                print(f"[WattzAp] connected {self.host}:{self.port}")
                return True
            except OSError as e:
                print(f"[WattzAp] unavailable: {e}")
                self.sock=None; self.reader=None
                return False

    def _disconnect(self, expected=None):
        with self.lock:
            if expected is not None and self.sock is not expected:
                return
            reader,self.reader=self.reader,None
            sock,self.sock=self.sock,None
        if reader:
            try: reader.close()
            except Exception: pass
        if sock:
            try: sock.close()
            except Exception: pass

    def send(self, obj):
        if not obj or not self.connect(): return
        sock=self.sock
        try:
            sock.sendall((json.dumps(obj,separators=(",",":"))+"\n").encode())
        except OSError:
            self._disconnect(sock)

    def receive(self):
        if not self.connect(): return None
        sock=self.sock; reader=self.reader
        try:
            line=reader.readline()
            if not line:
                self._disconnect(sock)
                return None
            return json.loads(line)
        except (OSError,ValueError):
            self._disconnect(sock)
            return None

    def close(self):
        self._disconnect()

class BrowserTransport:
    """Expose the existing synchronous send interface to BLE notification callbacks."""
    def __init__(self, server):
        self.server=server
        self.loop=asyncio.get_running_loop()

    def send(self, data):
        if not data: return
        def schedule():
            asyncio.create_task(self.server.publish(data))
        self.loop.call_soon_threadsafe(schedule)

    def close(self):
        pass


@dataclass
class Dev:
    address:str
    name:str
    roles:tuple

def roles_for(uuids):
    u={x.lower() for x in (uuids or [])}; r=[]
    if FTMS_SVC in u: r.append("trainer")
    if CSC_SVC in u: r.append("cadence")
    if HR_SVC in u: r.append("heartRate")
    if HID_SVC in u: r.append("mediaController")
    return tuple(r)

async def scan(seconds):
    print(f"Scanning BLE for {seconds:.0f}s...")
    results=await BleakScanner.discover(timeout=seconds,return_adv=True)
    out=[]
    for _,(d,a) in results.items():
        r=roles_for(a.service_uuids)
        if r:
            out.append(Dev(d.address,a.local_name or d.name or "Unknown",r))
    for d in out:
        print(f"  {d.name:<28} {d.address} [{', '.join(d.roles)}]")
    return out

def load(path):
    cfg={"trainer":None,"cadence":None,"heartRate":None,"mediaController":None}
    if path.exists():
        try: cfg.update(json.loads(path.read_text()))
        except Exception: pass
    return cfg

def save(path,cfg):
    path.write_text(json.dumps(cfg,indent=2)+"\n")
    print(f"Saved {path}")


def calibration_age_days(cfg):
    value=cfg.get("lastCalibration")
    if not value:
        return None
    try:
        calibrated=datetime.fromisoformat(value.replace("Z","+00:00"))
        if calibrated.tzinfo is None:
            calibrated=calibrated.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc)-calibrated).days
    except (TypeError,ValueError):
        return None


def warn_if_calibration_old(cfg):
    if not cfg.get("trainer"):
        return

    age=calibration_age_days(cfg)
    if age is None:
        print(
            "[FTMS] WARNING: trainer calibration has not been recorded. "
            "Run ble_bridge.py --calibrate.",
            file=sys.stderr)
    elif age >= CALIBRATION_WARNING_DAYS:
        print(
            f"[FTMS] WARNING: trainer calibration is {age} days old. "
            "Run ble_bridge.py --calibrate.",
            file=sys.stderr)


def record_calibration(path,cfg):
    cfg["lastCalibration"]=datetime.now(timezone.utc).isoformat(
        timespec="seconds").replace("+00:00","Z")
    save(path,cfg)

def choose(label,devices,role,current):
    c=[d for d in devices if role in d.roles]
    print(f"\n{label}")
    for i,d in enumerate(c,1): print(f"  {i}. {d.name} ({d.address})")
    s=input(f"Select [current={current or 'none'}; Enter keep, - clear]: ").strip()
    if not s: return current
    if s=="-": return None
    try:
        n=int(s)
        return c[n-1].address if 1<=n<=len(c) else current
    except ValueError:
        return s

class CSC:
    def __init__(self):
        self.wr=self.wt=self.cr=self.ct=None
    def parse(self,b):
        if not b:return {}
        flags=b[0]; o=1; out={}
        if flags&1 and len(b)>=o+6:
            wr=struct.unpack_from("<I",b,o)[0]; wt=struct.unpack_from("<H",b,o+4)[0]; o+=6
            if self.wr is not None:
                dr=(wr-self.wr)&0xffffffff; dt=(wt-self.wt)&0xffff
                if dt: out.update(rotations=dr,elapsedMs=round(dt*1000/1024))
            self.wr,self.wt=wr,wt
        if flags&2 and len(b)>=o+4:
            cr=struct.unpack_from("<H",b,o)[0]; ct=struct.unpack_from("<H",b,o+2)[0]
            if self.cr is not None:
                dr=(cr-self.cr)&0xffff; dt=(ct-self.ct)&0xffff
                if dt:
                    rpm=round(60*dr/(dt/1024))
                    if 0<=rpm<=300: out["cadence"]=rpm
            self.cr,self.ct=cr,ct
        return out

def parse_hr(b):
    if len(b)<2:return None
    return struct.unpack_from("<H",b,1)[0] if (b[0]&1 and len(b)>=3) else b[1]

def parse_ftms(b):
    if len(b)<2:return {}
    f=struct.unpack_from("<H",b,0)[0]; o=2; out={}
    def need(n):
        nonlocal o
        if len(b)<o+n:return False
        o+=n; return True
    if not(f&1):
        if not need(2): return out
    if f&(1<<1):
        if not need(2): return out
    if f&(1<<2):
        if len(b)<o+2:return out
        out["cadence"]=round(struct.unpack_from("<H",b,o)[0]/2); o+=2
    if f&(1<<3):
        if not need(2): return out
    if f&(1<<4):
        if not need(3): return out
    if f&(1<<5):
        if not need(2): return out
    if f&(1<<6):
        if len(b)<o+2:return out
        p=struct.unpack_from("<h",b,o)[0]; o+=2
        if p>=0: out["power"]=p
    if f&(1<<7):
        if not need(2): return out
    if f&(1<<8):
        if not need(5): return out
    if f&(1<<9) and len(b)>=o+1:
        out["heartRate"]=b[o]
    return out

def select_ftms_cadence(telemetry, external_cadence, cadence_supported):
    """Use trainer cadence only if no external CSC sensor is configured.

    If the trainer advertises instantaneous cadence but omits a value in a
    notification, publish zero. Do not invent cadence for trainers such as
    the D100 that do not advertise it.
    """
    if external_cadence:
        telemetry.pop("cadence", None)
    elif cadence_supported:
        telemetry.setdefault("cadence", 0)
    return telemetry


class VirtualGears:
    """
    Small, deliberately trainer-independent virtual gear state.

    For the first implementation the BLE media controller only changes this
    value and prints it. Once the button mapping is verified on real hardware,
    the gear can be used by the trainer-control layer without changing the
    input handling.
    """
    def __init__(self, initial=DEFAULT_VIRTUAL_GEAR):
        self.gear=max(MIN_VIRTUAL_GEAR,min(MAX_VIRTUAL_GEAR,int(initial)))
        self.changed=asyncio.Event()

    def show(self):
        print(f"[GEAR] {self.gear}/{MAX_VIRTUAL_GEAR}")

    def up(self):
        old=self.gear
        self.gear=min(MAX_VIRTUAL_GEAR,self.gear+1)
        if self.gear!=old:
            self.show()
            self.changed.set()

    def down(self):
        old=self.gear
        self.gear=max(MIN_VIRTUAL_GEAR,self.gear-1)
        if self.gear!=old:
            self.show()
            self.changed.set()

    async def wait_changed(self):
        await self.changed.wait()
        self.changed.clear()


def media_button_from_report(data):
    """
    Decode the most common HID consumer-control reports used by inexpensive
    BLE media remotes.

    Consumer usages:
      0x00b5 next track
      0x00b6 previous track
      0x00e9 volume up
      0x00ea volume down

    Some remotes send the usage as a little-endian 16-bit value, others as
    a one-byte low usage value. Release packets (all zeroes) are ignored.

    Returns "up", "down" or None. Unknown non-zero reports are printed by the
    caller so a controller with a different report layout can easily be mapped.
    """
    b=bytes(data)
    if not b or not any(b):
        return None

    usages=set()
    for i in range(len(b)-1):
        usages.add(b[i] | (b[i+1] << 8))
    usages.update(b)

    if 0x00b5 in usages or 0x00e9 in usages:
        return "up"
    if 0x00b6 in usages or 0x00ea in usages:
        return "down"
    return None


def parse_resistance_range(data):
    """
    FTMS Supported Resistance Level Range is three little-endian SINT16
    values: minimum, maximum and minimum increment. Keep the values in the
    trainer's native FTMS units so the same raw value can be sent back to the
    Set Target Resistance Level procedure.
    """
    b=bytes(data)
    if len(b)<6:
        raise ValueError(f"invalid resistance range: {b.hex()}")
    minimum,maximum,increment=struct.unpack_from("<hhh",b,0)
    if maximum<=minimum:
        raise ValueError(
            f"invalid resistance range {minimum}..{maximum}")
    if increment<=0:
        increment=1
    return minimum,maximum,increment


def resistance_for(
        gradient,
        gear,
        resistance_range,
        gear_resistance_low,
        gear_resistance_high,
        gradient_resistance_per_percent):
    minimum,maximum,increment=resistance_range
    span=maximum-minimum

    if MAX_VIRTUAL_GEAR==MIN_VIRTUAL_GEAR:
        gear_fraction=0.5
    else:
        gear_fraction=(gear-MIN_VIRTUAL_GEAR)/(
            MAX_VIRTUAL_GEAR-MIN_VIRTUAL_GEAR)

    flat_fraction=(
        gear_resistance_low
        + gear_fraction*(gear_resistance_high-gear_resistance_low)
    )
    target_fraction=(
        flat_fraction
        + float(gradient)*gradient_resistance_per_percent
    )
    target_fraction=max(0.0,min(1.0,target_fraction))

    raw=minimum+target_fraction*span

    # Quantise to the trainer's advertised minimum increment.
    steps=round((raw-minimum)/increment)
    raw=minimum+steps*increment
    return int(max(minimum,min(maximum,raw)))


class ControlState:
    """
    Latest trainer-control state received from WattzAp.

    The most recently received control type selects the trainer mode:
      gradient    -> FTMS simulation mode (0x11)
      targetPower -> FTMS ERG mode (0x05)

    Repeated values are suppressed so WattzAp can safely include the same
    control value in consecutive return messages.
    """
    def __init__(self):
        self.mode=None
        self.value=None
        self.changed=asyncio.Event()

    def set_gradient(self, gradient):
        gradient=float(gradient)
        if (self.mode=="gradient" and self.value is not None
                and abs(gradient-self.value)<0.01):
            return
        self.mode="gradient"
        self.value=gradient
        self.changed.set()

    def set_target_power(self, watts):
        watts=int(watts)
        if self.mode=="targetPower" and self.value==watts:
            return
        self.mode="targetPower"
        self.value=watts
        self.changed.set()

    async def next_control(self):
        await self.changed.wait()
        self.changed.clear()
        return self.mode,self.value


class FTMSController:
    def __init__(self, client):
        self.client=client
        self.lock=asyncio.Lock()
        self.pending=None
        # Remember only a target positively acknowledged by the FTMS control
        # point on THIS connection. A new controller is built after reconnect.
        self.confirmed_resistance=None
        self.active_control_mode=None

    def _indication(self, _, data):
        b=bytes(data)
        if len(b)<3 or b[0]!=FTMS_RESPONSE_CODE:
            return
        request_opcode=b[1]; result=b[2]; response=bytes(b[3:])
        # Indications are responses to a particular FTMS opcode. Ignore
        # unrelated/late indications rather than confirming the wrong command.
        if self.pending is not None:
            expected_opcode,future=self.pending
            if future.done():
                return
            if request_opcode==expected_opcode:
                future.set_result((request_opcode,result,response))
            else:
                logging.warning(
                    "[FTMS] Unexpected control response for opcode 0x%02x "
                    "(waiting for 0x%02x)", request_opcode, expected_opcode)

    async def start(self,start_machine=True):
        await self.client.start_notify(FTMS_CONTROL,self._indication)
        await self.command(bytes([FTMS_REQUEST_CONTROL]),"request control")
        if start_machine:
            await self.command(bytes([FTMS_START_RESUME]),"start/resume")

    async def command(self, payload, label):
        async with self.lock:
            loop=asyncio.get_running_loop()
            future=loop.create_future()
            self.pending=(payload[0],future)
            try:
                await self.client.write_gatt_char(FTMS_CONTROL,payload,response=True)
                # GATT write completion alone is not FTMS acknowledgement.
                # Wait for the matching Control Point indication (0x80,
                # requested opcode, success code 0x01).
                request,result,response=await asyncio.wait_for(future,3.0)
            finally:
                self.pending=None

            if request!=payload[0]:
                raise RuntimeError(
                    f"FTMS {label}: response opcode 0x{request:02x} "
                    f"does not match request 0x{payload[0]:02x}")
            if result!=FTMS_SUCCESS:
                raise RuntimeError(
                    f"FTMS {label} rejected: result 0x{result:02x}")
            return response

    async def set_gradient(self, gradient):
        gradient=max(-327.68,min(327.67,float(gradient)))
        wind=max(-32.768,min(32.767,SIM_WIND_SPEED_MS))
        crr=max(0,min(0.0255,SIM_CRR))
        cw=max(0,min(2.55,SIM_WIND_RESISTANCE))

        payload=struct.pack(
            "<BhhBB",
            FTMS_SET_SIMULATION,
            round(wind*1000),
            round(gradient*100),
            round(crr/0.0001),
            round(cw/0.01))
        await self.command(payload,f"set gradient {gradient:.2f}%")
        self.active_control_mode="simulation"
        self.confirmed_resistance=None
        print(f"[FTMS] simulation gradient {gradient:.2f}%")

    async def set_resistance(self, resistance):
        """Send only changed targets, after the trainer ACKs the previous one.

        The FTMS Control Point response acknowledges acceptance, not a
        readback of the actual physical resistance. A failed/absent response
        never updates the confirmed target and is propagated for recovery.
        """
        resistance=max(-32768,min(32767,int(resistance)))
        if (self.active_control_mode=="resistance"
                and self.confirmed_resistance==resistance):
            return False

        payload=struct.pack("<Bh",FTMS_SET_TARGET_RESISTANCE,resistance)
        try:
            await self.command(payload,f"set resistance {resistance}")
        except BaseException:
            # Uncertain command outcome: do not suppress a future attempt.
            self.confirmed_resistance=None
            raise
        self.active_control_mode="resistance"
        self.confirmed_resistance=resistance
        print(f"[FTMS] resistance target {resistance} (acknowledged)")
        return True

    async def set_target_power(self, watts):
        # FTMS Set Target Power uses a signed 16-bit value in watts.
        watts=max(-32768,min(32767,int(watts)))
        payload=struct.pack("<Bh",FTMS_SET_TARGET_POWER,watts)
        await self.command(payload,f"set target power {watts} W")
        self.active_control_mode="erg"
        self.confirmed_resistance=None
        print(f"[FTMS] ERG target power {watts} W")

    async def start_spin_down(self):
        response=await self.command(
            bytes([FTMS_SPIN_DOWN_CONTROL,FTMS_SPIN_DOWN_START]),
            "start spin-down calibration")
        if len(response)<4:
            raise RuntimeError(
                "FTMS spin-down response did not include target speeds")
        low_raw,high_raw=struct.unpack_from("<HH",response,0)
        return low_raw/100.0,high_raw/100.0


async def calibrate_trainer(addr,config_path,cfg):
    """Run the FTMS spin-down procedure without involving WattzAp."""
    c=None
    status_queue=asyncio.Queue()

    def status_callback(_,data):
        b=bytes(data)
        if len(b)>=2 and b[0]==FTMS_STATUS_SPIN_DOWN:
            status_queue.put_nowait(b[1])

    try:
        print(f"[CAL] connecting to trainer {addr}")
        c=await connect_ble(addr)

        features=await c.read_gatt_char(FTMS_FEATURE)
        _,target_features=print_ftms_features(features)
        if target_features is None or not (target_features & (1<<15)):
            raise RuntimeError(
                "trainer does not advertise FTMS spin-down control")

        await c.start_notify(FTMS_STATUS,status_callback)

        controller=FTMSController(c)
        # Spin-down requires control permission, but it is not a ride:
        # do not send Start/Resume before calibration.
        await controller.start(start_machine=False)
        print("[CAL] FTMS control acquired")

        low_speed,high_speed=await controller.start_spin_down()
        print(
            f"[CAL] spin-down started; accelerate to "
            f"{low_speed:.2f}-{high_speed:.2f} km/h")

        deadline=asyncio.get_running_loop().time()+120.0
        while True:
            remaining=deadline-asyncio.get_running_loop().time()
            if remaining<=0:
                raise RuntimeError("spin-down calibration timed out")

            status=await asyncio.wait_for(status_queue.get(),remaining)

            if status==FTMS_SPIN_DOWN_REQUESTED:
                print(
                    f"[CAL] accelerate to "
                    f"{low_speed:.2f}-{high_speed:.2f} km/h")
            elif status==FTMS_SPIN_DOWN_STOP_PEDALING:
                print("[CAL] target speed reached - stop pedalling and coast")
            elif status==FTMS_SPIN_DOWN_SUCCESS:
                print("[CAL] calibration successful")
                record_calibration(config_path,cfg)
                return True
            elif status==FTMS_SPIN_DOWN_ERROR:
                raise RuntimeError("trainer reported calibration failure")
            else:
                print(f"[CAL] unknown spin-down status 0x{status:02x}")
    finally:
        if c is not None:
            try:
                if c.is_connected:
                    await c.disconnect()
            except Exception:
                pass


async def receive_controls(w,state):
    while True:
        try:
            message=await asyncio.to_thread(w.receive)
            if not message:
                await asyncio.sleep(0.2)
                continue

            if message.get("type")!="control":
                continue

            # ERG takes precedence if both happen to be present.
            if "targetPower" in message:
                try:
                    watts=int(message["targetPower"])
                    if watts < 0:
                        raise ValueError
                    state.set_target_power(watts)
                except (TypeError,ValueError):
                    print("[WattzAp] invalid targetPower",
                          message.get("targetPower"))

            elif "gradient" in message:
                try:
                    state.set_gradient(float(message["gradient"]))
                except (TypeError,ValueError):
                    print("[WattzAp] invalid gradient",
                          message.get("gradient"))

        except asyncio.CancelledError:
            raise
        except Exception as e:
            print("[WattzAp] control receive error",e)
            await asyncio.sleep(1)


async def apply_controls(
        controller,
        state,
        gears,
        resistance_range,
        use_virtual_gears,
        gradient_scale,
        gear_resistance_low,
        gear_resistance_high,
        gradient_resistance_per_percent):
    async def apply(mode,value):
        if mode=="targetPower":
            # ERG remains exactly as before. Virtual gears deliberately do
            # nothing while WattzAp is prescribing target power.
            await controller.set_target_power(value)

        elif mode=="gradient":
            effective_gradient=float(value)*gradient_scale

            if use_virtual_gears and resistance_range is not None:
                gear=gears.gear
                resistance=resistance_for(
                    effective_gradient,
                    gear,
                    resistance_range,
                    gear_resistance_low,
                    gear_resistance_high,
                    gradient_resistance_per_percent)
                changed=await controller.set_resistance(resistance)
                if changed:
                    print(
                        f"[GEAR] {gear}/{MAX_VIRTUAL_GEAR} "
                        f"gradient {value:.2f}% "
                        f"(scaled {effective_gradient:.2f}%) "
                        f"-> resistance {resistance}")
            else:
                # Preserve existing simulation behaviour if virtual gears are
                # not configured or the trainer did not expose a usable range.
                await controller.set_gradient(effective_gradient)

    # Re-apply the last known WattzAp control after a BLE reconnect.
    if state.mode is not None:
        state.changed.clear()
        await apply(state.mode,state.value)

    while True:
        control_wait=asyncio.create_task(state.changed.wait())
        gear_wait=asyncio.create_task(gears.changed.wait())

        done,pending=await asyncio.wait(
            (control_wait,gear_wait),
            return_when=asyncio.FIRST_COMPLETED)

        for task in pending:
            task.cancel()
        await asyncio.gather(*pending,return_exceptions=True)

        if control_wait in done:
            state.changed.clear()
            if state.mode is not None:
                await apply(state.mode,state.value)

        if gear_wait in done:
            gears.changed.clear()
            # A gear shift only changes trainer load in slope mode.
            if state.mode=="gradient":
                await apply(state.mode,state.value)


# Only unconsumed media keys are sent to the frontend. The frontend is free
# to ignore these messages; the bridge does not change any camera/ride state.
def publish_media_button(transport, button, action, code, platform):
    print(f"[MEDIA] {button} {action} ({platform}: {code})", flush=True)
    if transport is not None:
        transport.send({
            "type": "media_button",
            "button": button,
            "action": action,
            "code": str(code),
            "source": platform,
        })


def linux_media_button(code):
    # Use symbolic names from evdev so this also works with older evdev builds.
    name=ecodes.KEY.get(code, str(code))
    if isinstance(name, list):
        name=name[0]
    mapping={
        "KEY_PLAYPAUSE":"play_pause",
        "KEY_NEXTSONG":"next_track",
        "KEY_PREVIOUSSONG":"previous_track",
        "KEY_HOMEPAGE":"homepage",
        "KEY_PLAY":"play",
        "KEY_PAUSE":"pause",
        "KEY_STOPCD":"stop",
        "KEY_MUTE":"mute",
        "KEY_MEDIA":"media",
        "KEY_SELECT":"select",
        "KEY_ENTER":"enter",
        "KEY_OK":"select",
    }
    return mapping.get(name, name.lower().removeprefix("key_")),name


async def keep_media_controller_linux(addr,gears,name=None,transport=None,
                                      probe=False):
    """Use BlueZ HID/evdev input; forward media events except system power keys."""
    if InputDevice is None:
        print("[MEDIA] python-evdev is required (pip install evdev)")
        return

    wanted=(name or "SmartRemote").lower()
    current_path=None
    device=None
    # Only the volume buttons control virtual gears. Track buttons are
    # forwarded to the frontend, never consumed as gear changes.
    up_codes={ecodes.KEY_VOLUMEUP}
    down_codes={ecodes.KEY_VOLUMEDOWN}

    while True:
        try:
            matches=[]
            for path in list_devices():
                try:
                    d=InputDevice(path)
                    if wanted in (d.name or "").lower():
                        matches.append(d)
                    else:
                        d.close()
                except Exception:
                    pass
            if not matches:
                if current_path is not None:
                    print(f"[MEDIA] controller disconnected: {name or 'SmartRemote'}")
                    current_path=None
                await asyncio.sleep(2)
                continue
            device=matches[0]
            for extra in matches[1:]:
                extra.close()
            if device.path!=current_path:
                current_path=device.path
                print(f"[MEDIA] controller ready: {device.name} ({device.path})")
                gears.show()
            async for event in device.async_read_loop():
                if event.type!=ecodes.EV_KEY:
                    continue
                if event.value not in (0,1,2):
                    continue
                action={0:"release",1:"press",2:"repeat"}[event.value]
                code=event.code
                if code in up_codes:
                    if event.value==1: gears.up()
                    if probe: print(f"[MEDIA TEST] gear_up {action} code={code}")
                elif code in down_codes:
                    if event.value==1: gears.down()
                    if probe: print(f"[MEDIA TEST] gear_down {action} code={code}")
                else:
                    button,keyname=linux_media_button(code)
                    # The remote can emit KEY_POWER on a long track press.
                    # Never forward a system power command to WattzAp.
                    # Linux itself may still show its shutdown dialog.
                    if keyname in ("KEY_POWER", "KEY_SLEEP", "KEY_SUSPEND", "KEY_HOMEPAGE"):
                        # System/secondary long-press keys are not used by WattzAp.
                        if probe:
                            print(f"[MEDIA TEST] ignored system key {action} ({keyname})")
                        continue
                    # No duplicate repeated actions; a press + release is
                    # sufficient for short/long presses in the browser.
                    if event.value!=2:
                        publish_media_button(transport,button,action,keyname,"linux")
                    elif probe:
                        print(f"[MEDIA TEST] {button} repeat ({keyname})")
        except asyncio.CancelledError:
            raise
        except PermissionError as e:
            print("[MEDIA] cannot read input device:",e)
            print("[MEDIA] add user to 'input' group or grant event-device access")
            await asyncio.sleep(5)
        except OSError:
            current_path=None
            await asyncio.sleep(2)
        except Exception as e:
            print("[MEDIA] controller error",e)
            await asyncio.sleep(2)
        finally:
            if device is not None:
                try: device.close()
                except Exception: pass
                device=None


async def keep_media_controller_windows(gears,transport=None,probe=False):
    """Windows global keyboard hook: media keys (not remote-specific).

    In probe mode other key presses are printed to identify how a remote's
    centre button is presented; ordinary keys are NOT forwarded to Wattzap.
    """
    import ctypes
    from ctypes import wintypes

    user32=ctypes.WinDLL("user32",use_last_error=True)
    kernel32=ctypes.WinDLL("kernel32",use_last_error=True)
    WH_KEYBOARD_LL=13
    WM_KEYDOWN=0x0100
    WM_KEYUP=0x0101
    WM_SYSKEYDOWN=0x0104
    WM_SYSKEYUP=0x0105
    WM_QUIT=0x0012
    PM_NOREMOVE=0x0000
    gear_keys={0xAF:"up",0xAE:"down"}
    # Windows Virtual-Key codes: media play/pause, browser home, and
    # application controls. Do not forward normal alphanumeric/Enter keys.
    # Windows power/sleep keys are intentionally not forwarded.
    media_keys={
        0xB0:"next_track", 0xB1:"previous_track",
        0xB3:"play_pause", 0xB2:"stop", 0xAD:"mute",
        0xA6:"browser_back", 0xA7:"browser_forward",
        # Browser Home (0xAC) is a secondary/long-press system key,
        # deliberately not forwarded.
        0xB4:"launch_mail", 0xB5:"launch_media", 0xB6:"launch_app1",
        0xB7:"launch_app2",
    }

    class KBDLLHOOKSTRUCT(ctypes.Structure):
        _fields_=[("vkCode",wintypes.DWORD),
                  ("scanCode",wintypes.DWORD),
                  ("flags",wintypes.DWORD),
                  ("time",wintypes.DWORD),
                  ("dwExtraInfo",ctypes.c_size_t)]

    HOOKPROC=ctypes.WINFUNCTYPE(ctypes.c_ssize_t,ctypes.c_int,
                                wintypes.WPARAM,wintypes.LPARAM)
    user32.SetWindowsHookExW.argtypes=(ctypes.c_int,HOOKPROC,
                                      wintypes.HINSTANCE,wintypes.DWORD)
    user32.SetWindowsHookExW.restype=wintypes.HANDLE
    user32.CallNextHookEx.argtypes=(wintypes.HANDLE,ctypes.c_int,
                                   wintypes.WPARAM,wintypes.LPARAM)
    user32.CallNextHookEx.restype=ctypes.c_ssize_t
    user32.UnhookWindowsHookEx.argtypes=(wintypes.HANDLE,)
    user32.UnhookWindowsHookEx.restype=wintypes.BOOL
    user32.GetMessageW.argtypes=(ctypes.POINTER(wintypes.MSG),
                                 wintypes.HWND,wintypes.UINT,wintypes.UINT)
    user32.GetMessageW.restype=ctypes.c_int
    user32.PeekMessageW.argtypes=(ctypes.POINTER(wintypes.MSG),
                                 wintypes.HWND,wintypes.UINT,wintypes.UINT,
                                 wintypes.UINT)
    user32.PeekMessageW.restype=wintypes.BOOL
    user32.TranslateMessage.argtypes=(ctypes.POINTER(wintypes.MSG),)
    user32.DispatchMessageW.argtypes=(ctypes.POINTER(wintypes.MSG),)
    user32.PostThreadMessageW.argtypes=(wintypes.DWORD,wintypes.UINT,
                                       wintypes.WPARAM,wintypes.LPARAM)
    user32.PostThreadMessageW.restype=wintypes.BOOL
    kernel32.GetCurrentThreadId.restype=wintypes.DWORD

    loop=asyncio.get_running_loop()
    ready=threading.Event()
    thread_id=[None]
    startup_error=[None]

    def worker():
        pressed=set()
        hook=None

        @HOOKPROC
        def callback(code,wparam,lparam):
            if code>=0:
                info=ctypes.cast(lparam,ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                key=int(info.vkCode)
                is_down=wparam in (WM_KEYDOWN,WM_SYSKEYDOWN)
                is_up=wparam in (WM_KEYUP,WM_SYSKEYUP)
                if key in gear_keys or key in media_keys or probe:
                    if is_down and key not in pressed:
                        pressed.add(key)
                        if key in gear_keys:
                            fn=gears.up if gear_keys[key]=="up" else gears.down
                            loop.call_soon_threadsafe(fn)
                            if probe:
                                loop.call_soon_threadsafe(
                                    print,f"[MEDIA TEST] gear_{gear_keys[key]} press vk=0x{key:02x}")
                        elif key in media_keys:
                            loop.call_soon_threadsafe(
                                publish_media_button,transport,media_keys[key],
                                "press",f"VK_0x{key:02X}","windows")
                        elif probe:
                            loop.call_soon_threadsafe(
                                print,f"[MEDIA TEST] unmapped press vk=0x{key:02x} scan=0x{info.scanCode:02x}")
                    elif is_up:
                        pressed.discard(key)
                        if key in media_keys:
                            loop.call_soon_threadsafe(
                                publish_media_button,transport,media_keys[key],
                                "release",f"VK_0x{key:02X}","windows")
                        elif probe:
                            loop.call_soon_threadsafe(
                                print,f"[MEDIA TEST] release vk=0x{key:02x} scan=0x{info.scanCode:02x}")
            # Preserve Windows normal media/volume behaviour.
            return user32.CallNextHookEx(hook,code,wparam,lparam)

        try:
            thread_id[0]=kernel32.GetCurrentThreadId()
            msg=wintypes.MSG()
            user32.PeekMessageW(ctypes.byref(msg),None,0,0,PM_NOREMOVE)
            hook=user32.SetWindowsHookExW(WH_KEYBOARD_LL,callback,None,0)
            if not hook:
                raise ctypes.WinError(ctypes.get_last_error())
            ready.set()
            while user32.GetMessageW(ctypes.byref(msg),None,0,0)>0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as exc:
            startup_error[0]=exc
            ready.set()
        finally:
            if hook:
                user32.UnhookWindowsHookEx(hook)

    t=threading.Thread(target=worker,name="WattzApMediaKeys",daemon=True)
    t.start()
    await asyncio.to_thread(ready.wait)
    if startup_error[0]:
        raise RuntimeError("Windows media-key listener failed") from startup_error[0]
    print("[MEDIA] Windows media keys ready (volume=gears; track/play=frontend)")
    if probe: print("[MEDIA TEST] probing all keyboard keys; test remote buttons, then Ctrl+C")
    gears.show()
    try:
        while t.is_alive():
            await asyncio.sleep(0.5)
    finally:
        if thread_id[0] is not None:
            user32.PostThreadMessageW(thread_id[0],WM_QUIT,0,0)
        await asyncio.to_thread(t.join,1.0)


async def keep_media_controller(addr,gears,name=None,transport=None,probe=False):
    if sys.platform=="win32":
        await keep_media_controller_windows(gears,transport,probe)
    elif sys.platform.startswith("linux"):
        await keep_media_controller_linux(addr,gears,name,transport,probe)
    else:
        print(f"[MEDIA] media keys unsupported on {sys.platform}")

async def keep_hr(addr,w):
    failures=0
    while True:
        c=None
        try:
            print("[BLE] HR",addr)
            def disconnected(_):
                print(f"[BLE] HR disconnected ({addr})",flush=True)
            c=await connect_ble(addr,on_disconnect=disconnected)
            failures=0
            await c.start_notify(
                HR_CHAR,
                lambda _,b: w.send({"heartRate":parse_hr(bytes(b))}))
            while c.is_connected:
                await asyncio.sleep(1)
            print(f"[BLE] HR connection ended ({addr})",flush=True)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print("[BLE] HR error",repr(e),flush=True)
        finally:
            if c is not None:
                try:
                    if c.is_connected:
                        await c.disconnect()
                except Exception:
                    pass
        failures+=1
        delay=reconnect_delay(failures)
        if BLE_MANAGER is not None:
            BLE_MANAGER.invalidate(addr)
        print(f"[BLE] HR retry in {delay}s (failure #{failures})",flush=True)
        await asyncio.sleep(delay)


async def keep_csc(addr,w):
    failures=0
    while True:
        c=None
        # CSC revolution counters belong to one BLE connection. Do not compare
        # the first sample after reconnect with counters from an older session.
        parser=CSC()
        last_valid_cadence=time.monotonic()
        cadence_is_zero=True
        disconnected_notified=False

        def clear_cadence(force=False):
            nonlocal cadence_is_zero
            # Avoid repeated timeout zeros, but explicitly clear on disconnect.
            if force or not cadence_is_zero:
                w.send({"cadence": 0})
                cadence_is_zero=True

        try:
            print("[BLE] CSC",addr)
            def disconnected(_):
                nonlocal disconnected_notified
                disconnected_notified=True
                clear_cadence(force=True)
                print(f"[BLE] CSC disconnected ({addr})",flush=True)
            c=await connect_ble(addr,on_disconnect=disconnected)
            failures=0

            def csc_cb(_,b):
                nonlocal last_valid_cadence, cadence_is_zero
                raw=bytes(b)
                x=parser.parse(raw)
                # Preserve the existing behaviour: when crank data is present
                # but no cadence can be calculated, send zero. Wheel-only
                # notifications must not reset the cadence timeout.
                if raw and (raw[0] & 0x02):
                    x.setdefault("cadence", 0)
                if "cadence" in x:
                    if x["cadence"] > 0:
                        last_valid_cadence=time.monotonic()
                        cadence_is_zero=False
                    else:
                        cadence_is_zero=True
                if x:
                    w.send(x)

            await c.start_notify(CSC_CHAR,csc_cb)
            # Clear any stale display state while waiting for the first sample.
            w.send({"cadence": 0})
            last_valid_cadence=time.monotonic()
            while c.is_connected:
                if (not cadence_is_zero and
                        time.monotonic()-last_valid_cadence >= CSC_CADENCE_TIMEOUT_SECONDS):
                    print(f"[BLE] CSC cadence inactive for "
                          f"{CSC_CADENCE_TIMEOUT_SECONDS:g}s; sending 0 RPM",flush=True)
                    clear_cadence()
                await asyncio.sleep(0.25)
            clear_cadence()
            print(f"[BLE] CSC connection ended ({addr})",flush=True)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print("[BLE] CSC error",repr(e),flush=True)
        finally:
            clear_cadence(force=not disconnected_notified)
            if c is not None:
                try:
                    if c.is_connected:
                        await c.disconnect()
                except Exception:
                    pass
        failures+=1
        delay=reconnect_delay(failures)
        if BLE_MANAGER is not None:
            BLE_MANAGER.invalidate(addr)
        print(f"[BLE] CSC retry in {delay}s (failure #{failures})",flush=True)
        await asyncio.sleep(delay)


async def keep_ftms(
        addr,
        w,
        cfg,
        control_state,
        gears,
        gradient_scale,
        virtual_gears,
        gear_resistance_low,
        gear_resistance_high,
        gradient_resistance_per_percent):
    failures=0
    while True:
        c=None
        control_task=None
        try:
            print("[BLE] FTMS",addr)
            def disconnected(_):
                print(f"[BLE] FTMS disconnected ({addr})",flush=True)
            c=await connect_ble(addr,on_disconnect=disconnected)
            failures=0

            # A trainer that advertises instantaneous cadence should send a
            # numeric RPM on every telemetry update; absent values become 0.
            # External CSC configuration always takes precedence, with no
            # automatic fallback if that sensor disconnects.
            cadence_supported=False

            def cb(_,b):
                x=select_ftms_cadence(
                    parse_ftms(bytes(b)),
                    external_cadence=bool(cfg.get("cadence")),
                    cadence_supported=cadence_supported)
                if cfg.get("heartRate"):
                    x.pop("heartRate",None)

                # Include the current virtual gear with trainer telemetry so
                # WattzAp can display it (for example "12/24").
                if virtual_gears:
                    x["gear"]=gears.gear
                    x["gearCount"]=MAX_VIRTUAL_GEAR

                if x:
                    w.send(x)

            resistance_range=None
            try:
                features=await c.read_gatt_char(FTMS_FEATURE)
                machine_features,_=print_ftms_features(features)
                cadence_supported=bool(
                    machine_features is not None and (machine_features & (1<<2)))
                print("[FTMS] cadence source: " + (
                    "external CSC" if cfg.get("cadence") else
                    "trainer" if cadence_supported else
                    "unavailable (trainer does not advertise cadence)"))
            except Exception as e:
                print("[FTMS] unable to read feature flags",e)

            if virtual_gears:
                try:
                    raw_range=await c.read_gatt_char(
                        FTMS_RESISTANCE_RANGE)
                    resistance_range=parse_resistance_range(raw_range)
                    rmin,rmax,rinc=resistance_range
                    print(
                        f"[FTMS] resistance range "
                        f"{rmin}..{rmax}, increment {rinc}")
                except Exception as e:
                    print(
                        "[FTMS] unable to read resistance range; "
                        "virtual gears will fall back to simulation mode:",
                        e)

            await c.start_notify(FTMS_DATA,cb)

            controller=FTMSController(c)
            await controller.start()
            print("[FTMS] control acquired")
            control_task=asyncio.create_task(
                apply_controls(
                    controller,
                    control_state,
                    gears,
                    resistance_range,
                    virtual_gears,
                    gradient_scale,
                    gear_resistance_low,
                    gear_resistance_high,
                    gradient_resistance_per_percent))

            while c.is_connected:
                if control_task.done():
                    # A lost/rejected FTMS acknowledgement must not silently
                    # kill control updates while telemetry remains connected.
                    # Re-raise the task's exception to trigger BLE recovery.
                    control_task.result()
                    raise RuntimeError("FTMS control task stopped unexpectedly")
                await asyncio.sleep(1)
            print(f"[BLE] FTMS connection ended ({addr})",flush=True)

        except asyncio.CancelledError:
            raise
        except Exception as e:
            print("[BLE] FTMS error",repr(e),flush=True)
        finally:
            if control_task:
                control_task.cancel()
                await asyncio.gather(
                    control_task,
                    return_exceptions=True)
            if c is not None:
                try:
                    if c.is_connected:
                        await c.disconnect()
                except Exception:
                    pass
        failures+=1
        delay=reconnect_delay(failures)
        if BLE_MANAGER is not None:
            BLE_MANAGER.invalidate(addr)
        print(f"[BLE] FTMS retry in {delay}s (failure #{failures})",flush=True)
        await asyncio.sleep(delay)


async def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--debug",action="store_true",help="enable verbose Bleak diagnostics")
    ap.add_argument("--scan",action="store_true")
    ap.add_argument("--configure",action="store_true")
    ap.add_argument("--scan-seconds",type=float,default=10)
    ap.add_argument("--config",type=Path,default=CONFIG)
    ap.add_argument("--trainer"); ap.add_argument("--cadence"); ap.add_argument("--hr")
    ap.add_argument("--media-controller")
    ap.add_argument("--test-media-keys",action="store_true",
                    help="probe remote buttons without WattzAp or a trainer")
    ap.add_argument("--probe-all-keys",action="store_true",
                    help="with --test-media-keys, print unrecognised Windows key codes")
    ap.add_argument("--save",action="store_true")
    ap.add_argument("--show-config",action="store_true")
    ap.add_argument(
        "--calibrate",action="store_true",
        help="run FTMS spin-down calibration on the configured trainer and exit")
    ap.add_argument("--host",default=HOST); ap.add_argument("--port",type=int,default=PORT)
    ap.add_argument("--web",action="store_true",help="serve the browser and WebSocket telemetry")
    ap.add_argument("--web-host",default="127.0.0.1")
    ap.add_argument("--web-port",type=int,default=28774)
    ap.add_argument(
        "--gradient-scale",
        type=float,
        default=DEFAULT_GRADIENT_SCALE,
        metavar="FACTOR",
        help=(
            "scale route gradient before trainer control "
            "(default: 1.0; e.g. 0.5 gives 50%% trainer difficulty)"
        ),
    )
    ap.add_argument(
        "--virtual-gears",
        action="store_true",
        help=(
            "enable virtual gearing: use the configured BLE media controller "
            "for gear changes and map gradient + gear to FTMS resistance"
        ),
    )
    ap.add_argument(
        "--gear-resistance-min",
        type=float,
        default=GEAR_RESISTANCE_LOW,
        metavar="FRACTION",
        help=(
            "flat-road resistance fraction for virtual gear 1 "
            "(default: 0.20)"
        ),
    )
    ap.add_argument(
        "--gear-resistance-max",
        type=float,
        default=GEAR_RESISTANCE_HIGH,
        metavar="FRACTION",
        help=(
            "flat-road resistance fraction for virtual gear 24 "
            "(default: 0.80)"
        ),
    )
    ap.add_argument(
        "--gradient-resistance",
        type=float,
        default=GRADIENT_RESISTANCE_PER_PERCENT,
        metavar="FRACTION_PER_PERCENT",
        help=(
            "fraction of trainer resistance range added per 1%% gradient "
            "(default: 0.02)"
        ),
    )
    a=ap.parse_args(); cfg=load(a.config)
    if a.debug:
        logging.basicConfig(level=logging.DEBUG,
                            format="%(asctime)s %(name)s %(levelname)s: %(message)s")

    if a.gradient_scale < 0:
        ap.error("--gradient-scale must be >= 0")
    if not 0 <= a.gear_resistance_min <= 1:
        ap.error("--gear-resistance-min must be between 0 and 1")
    if not 0 <= a.gear_resistance_max <= 1:
        ap.error("--gear-resistance-max must be between 0 and 1")
    if a.gear_resistance_min > a.gear_resistance_max:
        ap.error("--gear-resistance-min must be <= --gear-resistance-max")
    if a.gradient_resistance < 0:
        ap.error("--gradient-resistance must be >= 0")

    if a.test_media_keys:
        print("[GEAR] media-key test; press Ctrl+C to stop")
        await keep_media_controller(cfg.get("mediaController"),VirtualGears(),
                                    cfg.get("mediaControllerName"),
                                    probe=a.probe_all_keys or sys.platform.startswith("linux"))
        return

    if a.scan:
        await scan(a.scan_seconds); return
    if a.configure:
        ds=await scan(a.scan_seconds)
        cfg["trainer"]=choose("FTMS smart trainer",ds,"trainer",cfg.get("trainer"))
        cfg["cadence"]=choose("CSC cadence/speed sensor",ds,"cadence",cfg.get("cadence"))
        cfg["heartRate"]=choose("Heart-rate sensor",ds,"heartRate",cfg.get("heartRate"))
        if sys.platform=="win32":
            print("[GEAR] On Windows, pair the media remote in Bluetooth "
                  "settings; no BLE address is needed")
        else:
            cfg["mediaController"]=choose(
                "BLE media controller (used with --virtual-gears)",
                ds,
                "mediaController",
                cfg.get("mediaController"))
        if cfg.get("mediaController"):
            selected=next(
                (d for d in ds if d.address==cfg["mediaController"]),
                None)
            if selected:
                cfg["mediaControllerName"]=selected.name
        else:
            cfg["mediaControllerName"]=None
        save(a.config,cfg)
    if a.trainer: cfg["trainer"]=a.trainer
    if a.cadence: cfg["cadence"]=a.cadence
    if a.hr: cfg["heartRate"]=a.hr
    if a.media_controller: cfg["mediaController"]=a.media_controller
    if a.save: save(a.config,cfg)
    if a.show_config:
        print(json.dumps(cfg,indent=2)); return

    if a.calibrate:
        if not cfg.get("trainer"):
            print(
                "No FTMS trainer configured. Run --configure or use --trainer.",
                file=sys.stderr)
            return
        try:
            await calibrate_trainer(cfg["trainer"],a.config,cfg)
        except Exception as e:
            print(f"[CAL] calibration failed: {e}",file=sys.stderr)
        return

    warn_if_calibration_old(cfg)

    print(
        f"[FTMS] gradient scale {a.gradient_scale:.2f} "
        f"({a.gradient_scale*100:.0f}% trainer difficulty)")
    print(
        "[GEAR] drivetrain mode "
        + ("virtual" if a.virtual_gears else "physical"))
    if a.virtual_gears:
        print(
            "[GEAR] resistance mapping "
            f"gear1={a.gear_resistance_min:.3f}, "
            f"gear{MAX_VIRTUAL_GEAR}={a.gear_resistance_max:.3f}, "
            f"gradient={a.gradient_resistance:.3f}/%")
    control_state=ControlState()
    gears=VirtualGears()
    web_server=None
    if a.web:
        def on_control(message):
            if "targetPower" in message:
                control_state.set_target_power(message["targetPower"])
            elif "gradient" in message:
                control_state.set_gradient(message["gradient"])
        web_server = WebServer(
            APP_DIR,
            a.web_host,
            a.web_port,
            on_control
        )
        await web_server.start()
        w=BrowserTransport(web_server)
    else:
        w=WattzAp(a.host,a.port)
    # One initial BLE scan for all configured sensors, rather than one per
    # device. Subsequent reconnection attempts reuse the cache briefly.
    if any(cfg.get(k) for k in ("trainer","cadence","heartRate")):
        global BLE_MANAGER
        if BLE_MANAGER is None:
            BLE_MANAGER=BLEConnectionManager()
        try:
            await BLE_MANAGER.discover(force=True)
        except Exception as e:
            print(f"[BLE] Initial discovery failed: {e!r}; will retry",flush=True)
    tasks=[]
    if not a.web:
        tasks.append(asyncio.create_task(receive_controls(w,control_state)))
    if cfg.get("trainer"):
        tasks.append(asyncio.create_task(
            keep_ftms(
                cfg["trainer"],
                w,
                cfg,
                control_state,
                gears,
                a.gradient_scale,
                a.virtual_gears,
                a.gear_resistance_min,
                a.gear_resistance_max,
                a.gradient_resistance)))
        await asyncio.sleep(0.5)
    if cfg.get("cadence"):
        tasks.append(asyncio.create_task(
            keep_csc(cfg["cadence"],w)))
        await asyncio.sleep(0.5)
    if cfg.get("heartRate"):
        tasks.append(asyncio.create_task(
            keep_hr(cfg["heartRate"],w)))
        await asyncio.sleep(0.5)
    # Media events can reach the browser even without virtual gearing.
    if a.virtual_gears or a.web:
        if cfg.get("mediaController") or sys.platform=="win32":
            tasks.append(asyncio.create_task(
                keep_media_controller(
                    cfg.get("mediaController"),
                    gears,
                    cfg.get("mediaControllerName"),
                    transport=w)))
        elif a.virtual_gears:
            print(
                "[GEAR] --virtual-gears requested but no media controller "
                "is configured",
                file=sys.stderr)
    if not any(cfg.get(k) for k in ("trainer","cadence","heartRate")):
        print("No BLE devices configured.",file=sys.stderr)
        for t in tasks: t.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        w.close()
        if web_server: await web_server.close()
        return
    try:
        await asyncio.gather(*tasks)
    finally:
        for t in tasks:t.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        w.close()
        if web_server: await web_server.close()



if __name__=="__main__":
    try: asyncio.run(main())
    except KeyboardInterrupt: print("\nStopped.")
