"""A wrapper to use libusb. Default on linux, on Windows you have to install a generic driver for your camera"""

import sys
import usb.core
import usb.util

from . import *

def _formatUsbError(e):
 msg = str(e)
 if sys.platform.startswith('linux') and (getattr(e, 'errno', None) == 13 or 'Access denied' in msg):
  return msg + '\nHint: USB permission denied. Run with sudo (.venv/bin/python) or install 99-sony-pmca.rules into /etc/udev/rules.d/ and reload udev.'
 return msg

_SONY_SPECIAL_PIDS = (0x033a, 0x03e2, 0x02a9, 0x0336)

class _UsbContext(BaseUsbContext):
 def __init__(self, name, classType, driverClass):
  super(_UsbContext, self).__init__('libusb-%s' % name, classType)
  self._driverClass = driverClass
  self._backends = []

 def __exit__(self, *ex):
  for backend in self._backends:
   backend.close()
  self._backends = []

 def listDevices(self, vendor):
  return _listDevices(vendor, self.classType)

 def openDevice(self, device):
  backend = UsbBackend(device.handle)
  self._backends.append(backend)
  return self._driverClass(backend)


class MscContext(_UsbContext):
 def __init__(self):
  super(MscContext, self).__init__('MSC', USB_CLASS_MSC, None)

 def openDevice(self, device):
  backend = UsbBackend(device.handle)
  self._backends.append(backend)
  interface = next((interface for config in device.handle for interface in config), None)
  if interface is None:
   raise Exception('No USB interface found')
  if interface.bInterfaceProtocol in (0, 1):
   return MscCbiDriver(backend)
  elif interface.bInterfaceProtocol == 0x50:
   return MscBbbDriver(backend)
  else:
   raise Exception('Invalid protocol')

class MtpContext(_UsbContext):
 def __init__(self):
  super(MtpContext, self).__init__('MTP', USB_CLASS_PTP, MtpDriver)

class VendorSpecificContext(_UsbContext):
 def __init__(self):
  super(VendorSpecificContext, self).__init__('vendor-specific', USB_CLASS_VENDOR_SPECIFIC, GenericUsbDriver)


def _listDevices(vendor, classType):
 """Lists all detected USB devices"""
 for dev in usb.core.find(find_all=True, idVendor=vendor):
  interface = next((interface for config in dev for interface in config), None)
  if interface and interface.bInterfaceClass == classType:
   yield UsbDeviceHandle(dev, dev.idVendor, dev.idProduct)


def hasSonyMassStorageDevice(vendor=0x054c):
 """Return True if a Sony camera in normal Mass Storage mode is currently connected."""
 try:
  devices = list(usb.core.find(find_all=True, idVendor=vendor))
 except Exception:
  return False
 for dev in devices:
  if dev.idProduct in _SONY_SPECIAL_PIDS:
   continue
  try:
   iface = next((i for c in dev for i in c), None)
   if iface and iface.bInterfaceClass == USB_CLASS_MSC:
    return True
  except Exception:
   pass
  finally:
   try:
    usb.util.dispose_resources(dev)
   except Exception:
    pass
 return False


def reattachSonyMassStorage(vendor=0x054c):
 """Reattach Linux usb-storage kernel driver to any detached Sony mass storage camera."""
 if not sys.platform.startswith('linux'):
  return False
 reattached = False
 try:
  devices = list(usb.core.find(find_all=True, idVendor=vendor))
 except Exception:
  return False
 for dev in devices:
  if dev.idProduct in _SONY_SPECIAL_PIDS:
   continue
  try:
   iface = next((i for c in dev for i in c), None)
   if iface and iface.bInterfaceClass == USB_CLASS_MSC and not dev.is_kernel_driver_active(0):
    dev.attach_kernel_driver(0)
    reattached = True
  except Exception:
   pass
  finally:
   try:
    usb.util.dispose_resources(dev)
   except Exception:
    pass
 return reattached


class UsbBackend(BaseUsbBackend):
 """Bulk reading and writing to USB devices"""

 def __init__(self, device):
  self.dev = device
  self.dev.default_timeout = 5000
  self._detachedKernelDriver = False
  self._closed = False

 def close(self):
  if self._closed:
   return
  self._closed = True
  try:
   usb.util.release_interface(self.dev, 0)
  except Exception:
   pass
  if sys.platform.startswith('linux'):
   try:
    shouldReattach = self._detachedKernelDriver and self.dev.idProduct not in _SONY_SPECIAL_PIDS
    if not shouldReattach and self.dev.idProduct not in _SONY_SPECIAL_PIDS:
     iface = next((i for c in self.dev for i in c), None)
     if iface and iface.bInterfaceClass == USB_CLASS_MSC and not self.dev.is_kernel_driver_active(0):
      shouldReattach = True
    if shouldReattach:
     self.dev.attach_kernel_driver(0)
   except Exception:
    pass
   self._detachedKernelDriver = False
  try:
   usb.util.dispose_resources(self.dev)
  except Exception:
   pass

 def __del__(self):
  self.close()

 def getId(self):
  return self.dev.idVendor, self.dev.idProduct

 def getEndpoints(self):
  try:
   return self.dev.get_active_configuration()[(0, 0)]
  except usb.core.USBError as e:
   raise GenericUsbException(_formatUsbError(e)) from e

 def reset(self):
  try:
   if self.dev.is_kernel_driver_active(0):
    self.dev.detach_kernel_driver(0)
    self._detachedKernelDriver = True
  except NotImplementedError:
   pass
  except usb.core.USBError as e:
   raise GenericUsbException(_formatUsbError(e)) from e

 def clearHalt(self, ep):
  self.dev.clear_halt(ep)

 def read(self, ep, length, timeout=None):
  try:
   return self.dev.read(ep, length, timeout).tobytes()
  except usb.core.USBError as e:
   raise GenericUsbException(_formatUsbError(e)) from e

 def write(self, ep, data):
  try:
   self.dev.write(ep, data)
  except usb.core.USBError as e:
   raise GenericUsbException(_formatUsbError(e)) from e

 def classInterfaceRequestOut(self, request, value, index, data=b''):
  try:
   self.dev.ctrl_transfer(usb.util.CTRL_OUT | usb.util.CTRL_TYPE_CLASS | usb.util.CTRL_RECIPIENT_INTERFACE, request, value, index, data)
  except usb.core.USBError as e:
   raise GenericUsbException(_formatUsbError(e)) from e

 def vendorRequestOut(self, request, value, index, data=b''):
  try:
   self.dev.ctrl_transfer(usb.util.CTRL_OUT | usb.util.CTRL_TYPE_VENDOR | usb.util.CTRL_RECIPIENT_OTHER, request, value, index, data)
  except usb.core.USBError as e:
   raise GenericUsbException(_formatUsbError(e)) from e
