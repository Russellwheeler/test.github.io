# WiFi, clock (NTP) and uploading FIT files to intervals.icu.
# WiFi is only switched on at boot and after a run, so it never competes with the HR strap mid-run.
import os
import socket
import ssl
import time
from binascii import a2b_base64, b2a_base64
import network
import config
import certs
import secrets

# time.time() counts from 2000 on some MicroPython builds and from 1970 on others.
_EPOCH_FIX = 946684800 if time.gmtime(0)[0] == 2000 else 0


def unix_now():
    return time.time() + _EPOCH_FIX


def clock_set():
    return unix_now() > 1_700_000_000


_wlan = network.WLAN(network.STA_IF)


def wifi_on(timeout_s=12):
    _wlan.active(True)
    if not _wlan.isconnected():
        _wlan.connect(secrets.WIFI_SSID, secrets.WIFI_PASSWORD)
        t0 = time.ticks_ms()
        while not _wlan.isconnected() and time.ticks_diff(time.ticks_ms(), t0) < timeout_s * 1000:
            time.sleep_ms(100)
    if not _wlan.isconnected():
        return False
    if not clock_set():
        import ntptime
        for host in ("pool.ntp.org", "time.google.com"):
            try:
                ntptime.host = host
                ntptime.settime()               # sets the RTC to UTC
                break
            except OSError:
                pass
    return True


def wifi_off():
    try:
        _wlan.disconnect()
    except OSError:
        pass
    _wlan.active(False)


# ---------------------------------------------------------------- local time (for the FIT file)
def _days(y, m, d):
    """Days since 1970-01-01 (proleptic Gregorian)."""
    y -= m <= 2
    era = y // 400
    yoe = y - era * 400
    doy = (153 * (m + (-3 if m > 2 else 9)) + 2) // 5 + d - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    return era * 146097 + doe - 719468


def _nth_sunday(y, m, n):
    """Unix day of the nth Sunday of the month (n = -1: last)."""
    if n > 0:
        first = _days(y, m, 1)
        return first + (3 - first) % 7 + 7 * (n - 1)       # 1970-01-04 was a Sunday
    last = _days(y + (m == 12), m % 12 + 1, 1) - 1
    return last - (last - 3) % 7


def tz_offset(unix):
    """Seconds to add to UTC for local time, from UTC_OFFSET_H and the DST rule in config."""
    base = int(config.UTC_OFFSET_H * 3600)
    y = time.gmtime(unix - _EPOCH_FIX)[0]
    if config.DST == "EU":       # last Sunday of March to last Sunday of October, 01:00 UTC
        on = _nth_sunday(y, 3, -1) * 86400 + 3600
        off = _nth_sunday(y, 10, -1) * 86400 + 3600
    elif config.DST == "US":     # second Sunday of March to first Sunday of November, 02:00 local
        on = _nth_sunday(y, 3, 2) * 86400 + 7200 - base
        off = _nth_sunday(y, 11, 1) * 86400 + 7200 - base - 3600
    else:
        return base
    return base + (3600 if on <= unix < off else 0)


# ---------------------------------------------------------------- upload
HOST = "intervals.icu"
last_error = ""


def _quote(s):
    out = ""
    for ch in s:
        out += ch if ch.isalpha() or ch.isdigit() or ch in "-_." else "%%%02X" % ord(ch)
    return out


def _tls(root_der):
    ai = socket.getaddrinfo(HOST, 443, 0, socket.SOCK_STREAM)[0]
    s = socket.socket(ai[0], socket.SOCK_STREAM, ai[2])
    s.settimeout(20)
    try:
        s.connect(ai[-1])
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.load_verify_locations(cadata=root_der)
        return ctx.wrap_socket(s, server_hostname=HOST)
    except Exception:
        s.close()
        raise


def _connect(settings):
    """Verified TLS connection, trying the remembered root certificate first."""
    order = list(range(len(certs.ROOTS)))
    i = settings.get("root", 0)
    if i in order:
        order.remove(i)
        order.insert(0, i)
    for i in order:
        try:
            sock = _tls(a2b_base64(certs.ROOTS[i][1]))
            settings["root"] = i
            return sock
        except Exception as e:
            print("TLS with", certs.ROOTS[i][0], "failed:", e)
    raise OSError("couldn't verify intervals.icu's certificate")


def upload(path, name, external_id, settings):
    """POST /api/v1/athlete/{id}/activities (multipart), streaming the file. Returns
    "ok", "auth" (API key rejected) or "error" (see last_error)."""
    global last_error
    try:
        sock = _connect(settings)
    except Exception as e:
        last_error = str(e)
        return "error"
    try:
        b = "----cydTreadmill7MA4YWxk"
        head = ("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"%s.fit\"\r\n"
                "Content-Type: application/octet-stream\r\n\r\n" % (b, external_id)).encode()
        tail = ("\r\n--%s--\r\n" % b).encode()
        size = os.stat(path)[6]
        auth = b2a_base64(("API_KEY:" + secrets.INTERVALS_API_KEY).encode()).strip().decode()
        req = ("POST /api/v1/athlete/%s/activities?name=%s&external_id=%s HTTP/1.1\r\n"
               "Host: %s\r\nAuthorization: Basic %s\r\n"
               "Content-Type: multipart/form-data; boundary=%s\r\nContent-Length: %d\r\n"
               "Connection: close\r\n\r\n" % (secrets.INTERVALS_ATHLETE_ID, _quote(name), _quote(external_id),
                                              HOST, auth, b, len(head) + size + len(tail)))
        sock.write(req.encode())
        sock.write(head)
        buf = bytearray(1024)
        with open(path, "rb") as f:
            while True:
                n = f.readinto(buf)
                if not n:
                    break
                sock.write(memoryview(buf)[:n])
        sock.write(tail)
        status = sock.readline()                # b"HTTP/1.1 201 Created\r\n"
        try:
            code = int(status.split()[1])
        except (IndexError, ValueError):
            code = 0
        body = sock.read(600) or b""
        print("intervals.icu:", code)
        if 200 <= code < 300 or code == 409:    # 409: already uploaded
            return "ok"
        p = body.find(b"\r\n\r\n")
        last_error = "HTTP %d %s" % (code, body[p + 4:p + 80].decode("utf-8", "ignore") if p >= 0 else "")
        return "auth" if code in (401, 403) else "error"
    except Exception as e:
        last_error = str(e)
        return "error"
    finally:
        sock.close()
