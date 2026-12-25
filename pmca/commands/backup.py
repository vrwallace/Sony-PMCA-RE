import binascii

from ..backup import *
from ..platform.backup import BackupFileDataInterface, BackupInterface
from ..platform.tweaks import BooleanBackupTweak, LanguageTweak, RecLimit4kTweak, RecLimitTweak

def printHexDump(data, n=16, indent=0):
 for i in range(0, len(data), n):
  line = bytearray(data[i:i+n])
  hex = ' '.join('%02x' % c for c in line)
  text = ''.join(chr(c) if 0x21 <= c <= 0x7e else '.' for c in line)
  print('%*s%-*s %s' % (indent, '', n*3, hex, text))

def printBackupSummary(file):
 """Prints a human-readable summary of known properties in a Backup.bin file"""
 dataInterface = BackupFileDataInterface(file)
 bk = dataInterface.backup
 backup = BackupInterface(dataInterface)

 rows = [
  ('Backup revision', 'BK%d' % bk.revision),
  ('Region', bk.getRegion()),
  ('Protection (ID1)', 'Locked' if bk.getId1() else 'Unlocked'),
 ]

 strProps = [
  ('Model', 'modelName'),
  ('Android platform', 'androidPlatformVersion'),
 ]
 for label, prop in strProps:
  try:
   val = backup.readProp(prop).decode('latin1').rstrip('\0')
   if val:
    rows.append((label, val))
  except Exception:
   pass

 hexProps = [
  ('Product code', 'modelCode'),
  ('Serial number', 'serialNumber'),
 ]
 for label, prop in hexProps:
  try:
   val = binascii.hexlify(backup.readProp(prop)).decode('ascii').lstrip('0') or '0'
   rows.append((label, val))
  except Exception:
   pass

 tweaks = [
  ('Video rec limit', RecLimitTweak(backup)),
  ('4K rec limit', RecLimit4kTweak(backup)),
  ('Languages', LanguageTweak(backup)),
  ('PAL/NTSC selector', BooleanBackupTweak(backup, 'palNtscSelector')),
  ('USB app installer', BooleanBackupTweak(backup, 'usbAppInstaller')),
 ]
 for label, tweak in tweaks:
  if tweak.available():
   rows.append((label, tweak.strValue()))

 for k, v in rows:
  print('%-20s%s' % (k + ': ', v))

def printBackupCommand(file, summary=False):
 """Prints properties in a Backup.bin file"""
 if summary:
  printBackupSummary(file)
  return
 for id, property in BackupFile(file).listProperties():
  print('id=0x%08x, size=0x%04x, attr=0x%02x:' % (id, len(property.data), property.attr))
  printHexDump(property.data, indent=2)
  if property.resetData and property.resetData != property.data:
   print('reset data:')
   printHexDump(property.resetData, indent=2)
  print('')
