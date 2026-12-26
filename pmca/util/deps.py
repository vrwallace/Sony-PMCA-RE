"""Dependency checks and optional Linux installation helpers for Sony-PMCA-RE."""

from collections import namedtuple
import ctypes.util
import os
import shutil
import subprocess
import sys

DepStatus = namedtuple('DepStatus', 'id, name, installed, detail, fixable')

UDEV_RULE_DEST = '/etc/udev/rules.d/99-sony-pmca.rules'


def isLibusbInstalled():
 if ctypes.util.find_library('usb-1.0'):
  return True
 for path in [
  '/lib/x86_64-linux-gnu/libusb-1.0.so.0',
  '/usr/lib/x86_64-linux-gnu/libusb-1.0.so.0',
  '/usr/lib64/libusb-1.0.so.0',
  '/usr/lib/libusb-1.0.so.0',
 ]:
  if os.path.exists(path):
   return True
 return False


def isFfmpegInstalled():
 return shutil.which('ffmpeg') is not None


def isUdevRuleInstalled():
 if not sys.platform.startswith('linux'):
  return True
 return os.path.isfile(UDEV_RULE_DEST)


def getDesktopShortcutPath():
 return os.path.join(os.path.expanduser('~'), 'Desktop', 'Sony-PMCA-RE.desktop')


def isDesktopShortcutInstalled():
 if not sys.platform.startswith('linux'):
  return True
 return os.path.isfile(getDesktopShortcutPath())


def detectPackageManager():
 """Return (managerName, installCmdPrefix, packageMap) for the host Linux distro."""
 if not sys.platform.startswith('linux'):
  return None, None, {}
 if shutil.which('apt-get'):
  return 'apt-get', ['apt-get', 'install', '-y'], {
   'ffmpeg': 'ffmpeg',
   'libusb': 'libusb-1.0-0',
  }
 if shutil.which('dnf'):
  return 'dnf', ['dnf', 'install', '-y'], {
   'ffmpeg': 'ffmpeg',
   'libusb': 'libusb1',
  }
 if shutil.which('pacman'):
  return 'pacman', ['pacman', '-S', '--noconfirm'], {
   'ffmpeg': 'ffmpeg',
   'libusb': 'libusb',
  }
 return None, None, {}


def checkDependencies():
 """Return a list of DepStatus entries describing required and optional tools."""
 items = [
  DepStatus(
   'libusb',
   'libusb-1.0',
   isLibusbInstalled(),
   'USB communication with Sony cameras',
   sys.platform.startswith('linux'),
  ),
  DepStatus(
   'ffmpeg',
   'ffmpeg',
   isFfmpegInstalled(),
   'Video thumbnails, AVCHD .MTS remuxing, and video merging',
   sys.platform.startswith('linux'),
  ),
 ]
 if sys.platform.startswith('linux'):
  items.append(DepStatus(
   'udev',
   'Sony USB udev rule',
   isUdevRuleInstalled(),
   'Non-root USB access (/etc/udev/rules.d/99-sony-pmca.rules)',
   True,
  ))
  items.append(DepStatus(
   'desktop',
   'Desktop shortcut',
   isDesktopShortcutInstalled(),
   getDesktopShortcutPath(),
   True,
  ))
 return items


def _runElevated(args, logCb=None):
 log = logCb or (lambda msg: None)
 elevator = shutil.which('pkexec') or shutil.which('sudo')
 if not elevator:
  raise Exception('Neither pkexec nor sudo was found to run privileged install commands.')
 cmd = [elevator] + args
 log('Running: ' + ' '.join(cmd))
 res = subprocess.run(cmd, capture_output=True, text=True)
 if res.stdout.strip():
  log(res.stdout.strip())
 if res.returncode != 0:
  raise Exception(res.stderr.strip() or ('Command failed with exit code %d' % res.returncode))


def installSystemTools(depIds, logCb=None):
 """Install missing Linux system packages (ffmpeg, libusb) via pkexec/sudo."""
 log = logCb or (lambda msg: None)
 mgr, prefix, pkgMap = detectPackageManager()
 if not mgr:
  raise Exception('Unsupported package manager. Please install ffmpeg and libusb-1.0 manually.')
 pkgs = [pkgMap[d] for d in depIds if d in pkgMap]
 if not pkgs:
  log('No system packages need installation.')
  return
 if mgr == 'apt-get':
  _runElevated(['sh', '-c', 'apt-get update && apt-get install -y ' + ' '.join(pkgs)], logCb=log)
 else:
  _runElevated(prefix + pkgs, logCb=log)
 log('Installed system packages: ' + ', '.join(pkgs))


def installUdevRule(repoRoot, logCb=None):
 """Install 99-sony-pmca.rules into /etc/udev/rules.d/ and reload udev."""
 log = logCb or (lambda msg: None)
 src = os.path.join(repoRoot, '99-sony-pmca.rules')
 if not os.path.isfile(src):
  raise Exception('Rule file not found: %s' % src)
 _runElevated([
  'sh', '-c',
  'install -m 644 "%s" "%s" && udevadm control --reload-rules && udevadm trigger' % (src, UDEV_RULE_DEST),
 ], logCb=log)
 log('Installed Sony udev rule. Unplug and replug your camera USB cable to apply.')


def installDesktopShortcut(repoRoot, logCb=None):
 """Create/update ~/Desktop/Sony-PMCA-RE.desktop pointing to this repo and venv."""
 log = logCb or (lambda msg: None)
 desktopDir = os.path.join(os.path.expanduser('~'), 'Desktop')
 os.makedirs(desktopDir, exist_ok=True)
 dest = getDesktopShortcutPath()

 venvPython = os.path.join(repoRoot, '.venv', 'bin', 'python')
 pyExec = venvPython if os.path.isfile(venvPython) else sys.executable
 guiScript = os.path.join(repoRoot, 'pmca-gui.py')

 content = (
  '[Desktop Entry]\n'
  'Version=1.0\n'
  'Type=Application\n'
  'Name=Sony PMCA-RE\n'
  'Comment=Reverse engineering, tweaking, and media import tool for Sony cameras\n'
  'Path=%s\n'
  'Exec=%s %s\n'
  'Icon=camera-photo\n'
  'Terminal=false\n'
  'Categories=Utility;Photography;\n'
 ) % (repoRoot, pyExec, guiScript)

 with open(dest, 'w', encoding='utf-8') as f:
  f.write(content)
 os.chmod(dest, 0o755)
 if shutil.which('gio'):
  subprocess.run(['gio', 'set', dest, 'metadata::trusted', 'true'], capture_output=True)
 log('Created Desktop shortcut: %s' % dest)
 return dest
