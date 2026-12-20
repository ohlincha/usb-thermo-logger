"""Minimal ctypes binding to libusb-1.0: just what the DSO-2250 needs.

No Python packages required; libusb-1.0 is present on every Linux desktop
(Debian: libusb-1.0-0) and comes with Homebrew on macOS (brew install libusb).
"""
import ctypes
import ctypes.util
import time

_ERRORS = {
    -1: "I/O error", -2: "invalid parameter", -3: "access denied (udev rule?)",
    -4: "no such device (unplugged?)", -5: "not found", -6: "busy",
    -7: "timeout", -8: "overflow", -9: "pipe error (stall)",
    -10: "interrupted", -11: "out of memory", -12: "not supported",
}


class USBError(OSError):
    def __init__(self, code, what):
        self.code = code
        super().__init__(f"{what}: {_ERRORS.get(code, code)}")


class _DevDesc(ctypes.Structure):
    _fields_ = [("bLength", ctypes.c_uint8), ("bDescriptorType", ctypes.c_uint8),
                ("bcdUSB", ctypes.c_uint16), ("bDeviceClass", ctypes.c_uint8),
                ("bDeviceSubClass", ctypes.c_uint8), ("bDeviceProtocol", ctypes.c_uint8),
                ("bMaxPacketSize0", ctypes.c_uint8), ("idVendor", ctypes.c_uint16),
                ("idProduct", ctypes.c_uint16), ("bcdDevice", ctypes.c_uint16),
                ("iManufacturer", ctypes.c_uint8), ("iProduct", ctypes.c_uint8),
                ("iSerialNumber", ctypes.c_uint8), ("bNumConfigurations", ctypes.c_uint8)]


def _load():
    for name in (ctypes.util.find_library("usb-1.0"), "libusb-1.0.so.0",
                 "libusb-1.0.dylib", "/opt/homebrew/lib/libusb-1.0.dylib",
                 "/usr/local/lib/libusb-1.0.dylib", "libusb-1.0.dll"):
        if name:
            try:
                return ctypes.CDLL(name)
            except OSError:
                pass
    raise OSError("libusb-1.0 not found (Debian: sudo apt install libusb-1.0-0)")


_lib = _load()
_p = ctypes.c_void_p
_lib.libusb_init.argtypes = [ctypes.POINTER(_p)]
_lib.libusb_get_device_list.argtypes = [_p, ctypes.POINTER(ctypes.POINTER(_p))]
_lib.libusb_get_device_list.restype = ctypes.c_ssize_t
_lib.libusb_free_device_list.argtypes = [ctypes.POINTER(_p), ctypes.c_int]
_lib.libusb_get_device_descriptor.argtypes = [_p, ctypes.POINTER(_DevDesc)]
_lib.libusb_get_bus_number.argtypes = [_p]
_lib.libusb_get_bus_number.restype = ctypes.c_uint8
_lib.libusb_get_device_address.argtypes = [_p]
_lib.libusb_get_device_address.restype = ctypes.c_uint8
_lib.libusb_open.argtypes = [_p, ctypes.POINTER(_p)]
_lib.libusb_close.argtypes = [_p]
_lib.libusb_claim_interface.argtypes = [_p, ctypes.c_int]
_lib.libusb_release_interface.argtypes = [_p, ctypes.c_int]
_lib.libusb_set_interface_alt_setting.argtypes = [_p, ctypes.c_int, ctypes.c_int]
_lib.libusb_set_auto_detach_kernel_driver.argtypes = [_p, ctypes.c_int]
_lib.libusb_control_transfer.argtypes = [_p, ctypes.c_uint8, ctypes.c_uint8, ctypes.c_uint16,
                                         ctypes.c_uint16, ctypes.c_char_p, ctypes.c_uint16,
                                         ctypes.c_uint]
_lib.libusb_get_string_descriptor_ascii.argtypes = [_p, ctypes.c_uint8, ctypes.c_char_p,
                                                     ctypes.c_int]
_lib.libusb_bulk_transfer.argtypes = [_p, ctypes.c_uint8, ctypes.c_char_p, ctypes.c_int,
                                      ctypes.POINTER(ctypes.c_int), ctypes.c_uint]

_ctx = _p()
_rc = _lib.libusb_init(ctypes.byref(_ctx))
if _rc < 0:
    raise USBError(_rc, "libusb_init")


def find(vid, pid):
    """Return [(bus, address)] of attached devices with this vid:pid."""
    lst = ctypes.POINTER(_p)()
    n = _lib.libusb_get_device_list(_ctx, ctypes.byref(lst))
    out = []
    try:
        for i in range(max(n, 0)):
            d = _DevDesc()
            if _lib.libusb_get_device_descriptor(lst[i], ctypes.byref(d)) == 0 \
                    and d.idVendor == vid and d.idProduct == pid:
                out.append((_lib.libusb_get_bus_number(lst[i]),
                            _lib.libusb_get_device_address(lst[i])))
    finally:
        if n >= 0:
            _lib.libusb_free_device_list(lst, 1)
    return out


def wait_for(vid, pid, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if find(vid, pid):
            return True
        time.sleep(0.1)
    return False


class Device:
    """An opened device with one claimed interface."""

    def __init__(self, vid, pid, interface=0, alt=None):
        lst = ctypes.POINTER(_p)()
        n = _lib.libusb_get_device_list(_ctx, ctypes.byref(lst))
        self.h = _p()
        try:
            for i in range(max(n, 0)):
                d = _DevDesc()
                if _lib.libusb_get_device_descriptor(lst[i], ctypes.byref(d)) == 0 \
                        and d.idVendor == vid and d.idProduct == pid:
                    rc = _lib.libusb_open(lst[i], ctypes.byref(self.h))
                    if rc < 0:
                        raise USBError(rc, f"open {vid:04x}:{pid:04x}")
                    break
            else:
                raise USBError(-4, f"device {vid:04x}:{pid:04x}")
        finally:
            if n >= 0:
                _lib.libusb_free_device_list(lst, 1)
        _lib.libusb_set_auto_detach_kernel_driver(self.h, 1)
        self.interface = interface
        rc = _lib.libusb_claim_interface(self.h, interface)
        if rc < 0:
            _lib.libusb_close(self.h)
            raise USBError(rc, "claim interface")
        if alt is not None:
            rc = _lib.libusb_set_interface_alt_setting(self.h, interface, alt)
            if rc < 0:
                self.close()
                raise USBError(rc, "set alt setting")

    def ctrl_out(self, request, data=b"", value=0, index=0, timeout=500):
        rc = _lib.libusb_control_transfer(self.h, 0x40, request, value, index,
                                          bytes(data), len(data), timeout)
        if rc < 0:
            raise USBError(rc, f"control OUT 0x{request:02x}")
        return rc

    def ctrl_in(self, request, length, value=0, index=0, timeout=500):
        buf = ctypes.create_string_buffer(length)
        rc = _lib.libusb_control_transfer(self.h, 0xC0, request, value, index,
                                          buf, length, timeout)
        if rc < 0:
            raise USBError(rc, f"control IN 0x{request:02x}")
        return buf.raw[:rc]

    def string(self, index):
        """String descriptor `index` as text ('' if it cannot be read)."""
        buf = ctypes.create_string_buffer(256)
        rc = _lib.libusb_get_string_descriptor_ascii(self.h, index, buf, 256)
        return buf.raw[:rc].decode("ascii", "replace") if rc > 0 else ""

    def bulk_out(self, ep, data, timeout=500):
        done = ctypes.c_int()
        rc = _lib.libusb_bulk_transfer(self.h, ep, bytes(data), len(data),
                                       ctypes.byref(done), timeout)
        if rc < 0:
            raise USBError(rc, f"bulk OUT 0x{ep:02x}")
        return done.value

    def bulk_in(self, ep, length, timeout=500):
        buf = ctypes.create_string_buffer(length)
        done = ctypes.c_int()
        rc = _lib.libusb_bulk_transfer(self.h, ep, buf, length, ctypes.byref(done), timeout)
        if rc < 0:
            raise USBError(rc, f"bulk IN 0x{ep:02x}")
        return buf.raw[:done.value]

    def close(self):
        if self.h:
            _lib.libusb_release_interface(self.h, self.interface)
            _lib.libusb_close(self.h)
            self.h = _p()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
