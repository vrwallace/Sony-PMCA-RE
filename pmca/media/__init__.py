"""Media discovery, thumbnail preview, and import/merge helpers for Sony cameras."""

from collections import namedtuple
from datetime import datetime
import getpass
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

MediaItem = namedtuple('MediaItem', 'path, name, kind, category, size, mtime')

VIDEO_EXTS = {
 '.mts': 'AVCHD',
 '.m2ts': 'AVCHD',
 '.mp4': 'MP4',
}

PHOTO_EXTS = {
 '.jpg': 'JPG',
 '.jpeg': 'JPG',
 '.arw': 'RAW',
}

SONY_MEDIA_SUBDIRS = [
 os.path.join('PRIVATE', 'AVCHD', 'BDMV', 'STREAM'),
 'MP_ROOT',
 os.path.join('PRIVATE', 'M4ROOT', 'CLIP'),
 'DCIM',
]

SETTINGS_PATH = os.path.join(os.path.expanduser('~'), '.config', 'sony-pmca-re', 'settings.json')


def loadSettings():
 try:
  with open(SETTINGS_PATH, 'r', encoding='utf-8') as f:
   data = json.load(f)
   if isinstance(data, dict):
    return data
 except Exception:
  pass
 return {}


def saveSettings(updates):
 data = loadSettings()
 data.update(updates)
 try:
  os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
  with open(SETTINGS_PATH, 'w', encoding='utf-8') as f:
   json.dump(data, f, indent=2)
 except OSError:
  pass


def getDefaultImportDest():
 saved = loadSettings().get('import_dest')
 if saved:
  return saved
 for candidate in [
  '/mnt/Secondary/Videos',
  os.path.join(os.path.expanduser('~'), 'Videos'),
  os.path.expanduser('~'),
 ]:
  if os.path.isdir(candidate):
   return candidate
 return os.path.expanduser('~')


def formatSize(numBytes):
 size = float(numBytes)
 for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
  if size < 1024.0 or unit == 'TB':
   return ('%.1f %s' % (size, unit)) if unit != 'B' else ('%d B' % int(size))
  size /= 1024.0


def formatTimestamp(mtime):
 return datetime.fromtimestamp(mtime).strftime('%Y-%m-%d %H:%M:%S')


def _hasSonyMediaStructure(root):
 return any(os.path.isdir(os.path.join(root, sub)) for sub in SONY_MEDIA_SUBDIRS)


def findSonyMounts():
 """Find mounted directories that look like a Sony camera SD card."""
 roots = []
 if sys.platform.startswith('linux'):
  user = getpass.getuser()
  for base in [
   os.path.join('/media', user),
   os.path.join('/run/media', user),
   '/mnt',
  ]:
   if os.path.isdir(base):
    try:
     for entry in sorted(os.listdir(base)):
      full = os.path.join(base, entry)
      if os.path.isdir(full) and entry.upper() != 'PMHOME':
       roots.append(full)
    except OSError:
     pass
 elif sys.platform == 'darwin':
  if os.path.isdir('/Volumes'):
   try:
    for entry in sorted(os.listdir('/Volumes')):
     full = os.path.join('/Volumes', entry)
     if os.path.isdir(full) and entry.upper() != 'PMHOME':
      roots.append(full)
   except OSError:
    pass
 elif sys.platform == 'win32':
  import string
  for letter in string.ascii_uppercase[3:]:
   drive = '%s:\\' % letter
   if os.path.isdir(drive):
    roots.append(drive)

 sonyMounts = [r for r in roots if _hasSonyMediaStructure(r)]
 return sonyMounts


def scanMedia(rootPath):
 """Scan a Sony SD card root (or any selected folder) for videos and photos."""
 if not rootPath or not os.path.isdir(rootPath):
  return []

 searchDirs = [os.path.join(rootPath, sub) for sub in SONY_MEDIA_SUBDIRS if os.path.isdir(os.path.join(rootPath, sub))]
 if not searchDirs:
  searchDirs = [rootPath]

 items = []
 seen = set()
 for base in searchDirs:
  for dirpath, dirnames, filenames in os.walk(base):
   dirnames.sort()
   for fn in sorted(filenames):
    if fn.startswith('.'):
     continue
    ext = os.path.splitext(fn)[1].lower()
    if ext in VIDEO_EXTS:
     kind = VIDEO_EXTS[ext]
     category = 'video'
    elif ext in PHOTO_EXTS:
     kind = PHOTO_EXTS[ext]
     category = 'photo'
    else:
     continue
    fullPath = os.path.join(dirpath, fn)
    real = os.path.realpath(fullPath)
    if real in seen:
     continue
    seen.add(real)
    try:
     st = os.stat(fullPath)
    except OSError:
     continue
    items.append(MediaItem(fullPath, fn, kind, category, st.st_size, st.st_mtime))

 items.sort(key=lambda item: (item.mtime, item.name))
 return items


def generateThumbnailPng(path, maxWidth=220, maxHeight=160):
 """Extract a scaled PNG thumbnail for a video or photo using ffmpeg."""
 ffmpeg = shutil.which('ffmpeg')
 if not ffmpeg or not os.path.isfile(path):
  return None

 ext = os.path.splitext(path)[1].lower()
 isVideo = ext in VIDEO_EXTS
 scale = 'scale=%d:%d:force_original_aspect_ratio=decrease' % (maxWidth, maxHeight)

 seekOffsets = ['1', '0'] if isVideo else [None]
 for seek in seekOffsets:
  cmd = [ffmpeg, '-hide_banner', '-loglevel', 'error']
  if seek is not None:
   cmd += ['-ss', seek]
  cmd += ['-i', path, '-frames:v', '1', '-vf', scale, '-f', 'image2pipe', '-vcodec', 'png', '-']
  try:
   res = subprocess.run(cmd, capture_output=True, timeout=15)
   if res.returncode == 0 and res.stdout.startswith(b'\x89PNG'):
    return res.stdout
  except Exception:
   return None
 return None


def _uniquePath(destDir, filename):
 base, ext = os.path.splitext(filename)
 candidate = os.path.join(destDir, filename)
 i = 1
 while os.path.exists(candidate):
  candidate = os.path.join(destDir, '%s_%d%s' % (base, i, ext))
  i += 1
 return candidate


def _runFfmpegRemuxOrMerge(cmd, outPath, fallbackCmd=None):
 res = subprocess.run(cmd, capture_output=True, text=True)
 if res.returncode == 0 and os.path.isfile(outPath):
  return
 if fallbackCmd:
  res2 = subprocess.run(fallbackCmd, capture_output=True, text=True)
  if res2.returncode == 0 and os.path.isfile(outPath):
   return
  raise Exception('ffmpeg failed: %s' % (res2.stderr.strip() or res.stderr.strip()))
 raise Exception('ffmpeg failed: %s' % res.stderr.strip())


def _concatEscape(path):
 return path.replace("'", "'\\''")


def _copyFileWithProgress(src, dst, baseBytes, totalBytes, label, statusCb=None):
 """Copy a file in 4 MB chunks while reporting byte progress and speed."""
 chunkSize = 4 * 1024 * 1024
 copied = 0
 startTime = time.monotonic()
 lastEmit = 0.0
 with open(src, 'rb') as fsrc, open(dst, 'wb') as fdst:
  while True:
   buf = fsrc.read(chunkSize)
   if not buf:
    break
   fdst.write(buf)
   copied += len(buf)
   now = time.monotonic()
   if statusCb and (now - lastEmit >= 0.15 or copied == os.path.getsize(src)):
    elapsed = max(now - startTime, 0.001)
    mbps = (copied / (1024.0 * 1024.0)) / elapsed
    pct = min(100.0, ((baseBytes + copied) * 100.0 / totalBytes)) if totalBytes > 0 else 100.0
    statusCb(pct, '%s  (%.1f%% • %.1f MB/s)' % (label, pct, mbps))
    lastEmit = now
 try:
  shutil.copystat(src, dst)
 except OSError:
  pass
 return copied


def openFolder(path):
 """Open a folder in the OS file manager."""
 if not path or not os.path.isdir(path):
  raise Exception('Folder does not exist: %s' % path)
 if sys.platform.startswith('linux'):
  opener = shutil.which('xdg-open')
  if not opener:
   raise Exception('xdg-open not found')
  subprocess.Popen([opener, path])
 elif sys.platform == 'darwin':
  subprocess.Popen(['open', path])
 elif sys.platform == 'win32':
  os.startfile(path)


def safeEjectMount(mountPath, logCb=None):
 """Safely unmount a mounted SD card path before unplugging USB."""
 log = logCb or (lambda msg: None)
 if not mountPath or not os.path.exists(mountPath):
  raise Exception('Mount path not found: %s' % mountPath)

 if sys.platform.startswith('linux'):
  if shutil.which('findmnt') and shutil.which('udisksctl'):
   res = subprocess.run(['findmnt', '-n', '-o', 'SOURCE', '--target', mountPath], capture_output=True, text=True)
   dev = res.stdout.strip()
   if dev.startswith('/dev/'):
    log('Unmounting %s (%s)...' % (mountPath, dev))
    u = subprocess.run(['udisksctl', 'unmount', '-b', dev], capture_output=True, text=True)
    if u.returncode == 0:
     log(u.stdout.strip() or ('Safely unmounted %s. You can now unplug the USB cable.' % mountPath))
     return
    raise Exception(u.stderr.strip() or 'udisksctl unmount failed')
  if shutil.which('gio'):
   log('Unmounting %s...' % mountPath)
   u = subprocess.run(['gio', 'mount', '-u', mountPath], capture_output=True, text=True)
   if u.returncode == 0:
    log('Safely unmounted %s. You can now unplug the USB cable.' % mountPath)
    return
   raise Exception(u.stderr.strip() or 'gio mount -u failed')
  raise Exception('Could not find udisksctl or gio to safely eject.')
 elif sys.platform == 'darwin':
  u = subprocess.run(['diskutil', 'unmount', mountPath], capture_output=True, text=True)
  if u.returncode != 0:
   raise Exception(u.stderr.strip() or 'diskutil unmount failed')
  log('Safely unmounted %s.' % mountPath)
 else:
  raise Exception('Safe eject is currently implemented for Linux and macOS.')


def importMedia(items, destDir, mergeVideos=False, remuxMts=True, progressCb=None, statusCb=None):
 """Import selected media items into destDir, staging videos locally before merge/remux."""
 if not items:
  return []
 if not destDir:
  raise ValueError('No destination folder specified')

 os.makedirs(destDir, exist_ok=True)
 log = progressCb or (lambda msg: None)
 report = statusCb or (lambda pct, text: None)
 ffmpeg = shutil.which('ffmpeg')

 videos = sorted([it for it in items if it.category == 'video'], key=lambda it: (it.mtime, it.name))
 photos = sorted([it for it in items if it.category == 'photo'], key=lambda it: (it.mtime, it.name))
 totalCopyBytes = sum(it.size for it in videos) + sum(it.size for it in photos)
 doneBytes = 0
 outputs = []

 report(0.0, 'Starting import...')

 if videos and mergeVideos and len(videos) >= 2:
  if not ffmpeg:
   raise Exception('ffmpeg is required to merge videos, but was not found in PATH.')
  stamp = datetime.fromtimestamp(videos[0].mtime).strftime('%Y%m%d_%H%M%S')
  outPath = _uniquePath(destDir, 'Sony_%s_merged.mp4' % stamp)
  stagingDir = tempfile.mkdtemp(prefix='.pmca_staging_', dir=destDir)
  try:
   stagedPaths = []
   for idx, v in enumerate(videos, 1):
    staged = os.path.join(stagingDir, '%04d_%s' % (idx, v.name))
    label = 'Copying %s (%d/%d)' % (v.name, idx, len(videos))
    log('%s (%s) to local staging...' % (label, formatSize(v.size)))
    doneBytes += _copyFileWithProgress(v.path, staged, doneBytes, totalCopyBytes, label, statusCb=report)
    stagedPaths.append(staged)

   listPath = os.path.join(stagingDir, 'concat.txt')
   with open(listPath, 'w', encoding='utf-8') as tf:
    for sp in stagedPaths:
     tf.write("file '%s'\n" % _concatEscape(os.path.abspath(sp)))

   log('Merging %d local clips into %s...' % (len(stagedPaths), outPath))
   report(99.0 if photos == [] else (doneBytes * 100.0 / max(totalCopyBytes, 1)), 'Merging %d local clips with ffmpeg...' % len(stagedPaths))
   cmd = [
    ffmpeg, '-hide_banner', '-loglevel', 'error', '-y',
    '-f', 'concat', '-safe', '0', '-i', listPath,
    '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart',
    outPath,
   ]
   fallback = [
    ffmpeg, '-hide_banner', '-loglevel', 'error', '-y',
    '-f', 'concat', '-safe', '0', '-i', listPath,
    '-c', 'copy', '-movflags', '+faststart',
    outPath,
   ]
   _runFfmpegRemuxOrMerge(cmd, outPath, fallbackCmd=fallback)
  finally:
   shutil.rmtree(stagingDir, ignore_errors=True)
  try:
   os.utime(outPath, (videos[0].mtime, videos[0].mtime))
  except OSError:
   pass
  outputs.append(outPath)
  log('Merged video saved: %s (%s)' % (outPath, formatSize(os.path.getsize(outPath))))
 else:
  for idx, v in enumerate(videos, 1):
   ext = os.path.splitext(v.name)[1].lower()
   stem = os.path.splitext(v.name)[0]
   stamp = datetime.fromtimestamp(v.mtime).strftime('%Y%m%d_%H%M%S')
   label = 'Copying %s (%d/%d)' % (v.name, idx, len(videos))
   if remuxMts and ext in ('.mts', '.m2ts') and ffmpeg:
    outPath = _uniquePath(destDir, 'Sony_%s_%s.mp4' % (stamp, stem))
    stagingDir = tempfile.mkdtemp(prefix='.pmca_staging_', dir=destDir)
    try:
     staged = os.path.join(stagingDir, v.name)
     log('%s (%s) to local staging...' % (label, formatSize(v.size)))
     doneBytes += _copyFileWithProgress(v.path, staged, doneBytes, totalCopyBytes, label, statusCb=report)
     log('Remuxing local copy -> %s...' % os.path.basename(outPath))
     report(min(99.0, doneBytes * 100.0 / max(totalCopyBytes, 1)), 'Remuxing %s to .mp4...' % v.name)
     cmd = [
      ffmpeg, '-hide_banner', '-loglevel', 'error', '-y',
      '-i', staged, '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart',
      outPath,
     ]
     fallback = [
      ffmpeg, '-hide_banner', '-loglevel', 'error', '-y',
      '-i', staged, '-c', 'copy', '-movflags', '+faststart',
      outPath,
     ]
     _runFfmpegRemuxOrMerge(cmd, outPath, fallbackCmd=fallback)
    finally:
     shutil.rmtree(stagingDir, ignore_errors=True)
    try:
     os.utime(outPath, (v.mtime, v.mtime))
    except OSError:
     pass
   else:
    outPath = _uniquePath(destDir, v.name)
    log('Copying %s -> %s...' % (v.name, os.path.basename(outPath)))
    doneBytes += _copyFileWithProgress(v.path, outPath, doneBytes, totalCopyBytes, label, statusCb=report)
   outputs.append(outPath)

 for idx, p in enumerate(photos, 1):
  outPath = _uniquePath(destDir, p.name)
  label = 'Copying %s (%d/%d)' % (p.name, idx, len(photos))
  log('Copying %s -> %s...' % (p.name, os.path.basename(outPath)))
  doneBytes += _copyFileWithProgress(p.path, outPath, doneBytes, totalCopyBytes, label, statusCb=report)
  outputs.append(outPath)

 report(100.0, 'Done (%d file%s imported)' % (len(outputs), '' if len(outputs) == 1 else 's'))
 log('Import complete (%d output file%s in %s)' % (len(outputs), '' if len(outputs) == 1 else 's', destDir))
 return outputs
