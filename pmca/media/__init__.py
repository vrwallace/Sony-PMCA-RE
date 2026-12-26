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


def _probeDuration(path):
 ffprobe = shutil.which('ffprobe')
 if not ffprobe or not os.path.isfile(path):
  return 0.0
 try:
  res = subprocess.run(
   [ffprobe, '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=noprint_wrappers=1:nokey=1', path],
   capture_output=True, text=True, timeout=10,
  )
  if res.returncode == 0 and res.stdout.strip():
   return max(0.0, float(res.stdout.strip()))
 except Exception:
  pass
 return 0.0


def _buildFfmpegCmd(ffmpeg, inputArgs, outPath, audioDenoise=False, videoDenoise=False, useNvenc=False, copyAll=False):
 cmd = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-y'] + inputArgs
 if copyAll:
  return cmd + ['-c', 'copy', '-movflags', '+faststart', outPath]
 if videoDenoise:
  cmd += ['-vf', 'hqdn3d=3:2:4:3']
  if useNvenc:
   cmd += ['-c:v', 'h264_nvenc', '-preset', 'p5', '-cq', '20', '-pix_fmt', 'yuv420p']
  else:
   cmd += ['-c:v', 'libx264', '-preset', 'medium', '-crf', '18', '-pix_fmt', 'yuv420p']
 else:
  cmd += ['-c:v', 'copy']
 if audioDenoise:
  cmd += ['-af', 'highpass=f=80,afftdn=nf=-25']
 cmd += ['-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', outPath]
 return cmd


def _runFfmpegOne(cmd, outPath, totalDuration=0.0, label='', statusCb=None):
 runCmd = cmd[:4] + ['-progress', 'pipe:1', '-nostats'] + cmd[4:]
 proc = subprocess.Popen(runCmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
 lastEmit = 0.0
 if proc.stdout:
  for line in proc.stdout:
   line = line.strip()
   if statusCb and totalDuration > 0.0 and line.startswith('out_time_us='):
    try:
     us = int(line.split('=', 1)[1])
     now = time.monotonic()
     if now - lastEmit >= 0.2:
      pct = min(99.5, max(0.0, (us / 1000000.0) * 100.0 / totalDuration))
      statusCb(pct, '%s (%.1f%%)' % (label, pct))
      lastEmit = now
    except ValueError:
     pass
 stderrText = proc.stderr.read().strip() if proc.stderr else ''
 rc = proc.wait()
 if rc == 0 and os.path.isfile(outPath):
  return None
 return stderrText or ('ffmpeg exited with code %d' % rc)


def _runFfmpegPipeline(ffmpeg, inputArgs, outPath, audioDenoise=False, videoDenoise=False, totalDuration=0.0, label='Processing', statusCb=None):
 attempts = []
 if videoDenoise and os.path.exists('/dev/nvidia0'):
  attempts.append(_buildFfmpegCmd(ffmpeg, inputArgs, outPath, audioDenoise=audioDenoise, videoDenoise=True, useNvenc=True))
 attempts.append(_buildFfmpegCmd(ffmpeg, inputArgs, outPath, audioDenoise=audioDenoise, videoDenoise=videoDenoise, useNvenc=False))
 if audioDenoise:
  # Fallback if source clip has no audio stream
  attempts.append(_buildFfmpegCmd(ffmpeg, inputArgs, outPath, audioDenoise=False, videoDenoise=videoDenoise, useNvenc=False))
 if not videoDenoise and not audioDenoise:
  attempts.append(_buildFfmpegCmd(ffmpeg, inputArgs, outPath, copyAll=True))

 lastErr = ''
 for cmd in attempts:
  err = _runFfmpegOne(cmd, outPath, totalDuration=totalDuration, label=label, statusCb=statusCb)
  if err is None:
   return
  lastErr = err
 raise Exception('ffmpeg failed: %s' % lastErr)


def _concatEscape(path):
 return path.replace("'", "'\\''")


def _copyFileWithProgress(src, dst, baseBytes, totalBytes, label, statusCb=None):
 """Copy a file in 4 MB chunks while reporting byte progress and speed."""
 chunkSize = 4 * 1024 * 1024
 fileSize = os.path.getsize(src)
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
   if statusCb and (now - lastEmit >= 0.15 or copied == fileSize):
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


def isRemovableMount(path):
 """Return True if path resides on a removable/USB block device (Linux)."""
 if not path or not os.path.exists(path):
  return False
 if not sys.platform.startswith('linux'):
  return True
 if not (shutil.which('findmnt') and shutil.which('lsblk')):
  return path.startswith(('/media/', '/run/media/'))
 try:
  res = subprocess.run(['findmnt', '-n', '-o', 'SOURCE', '--target', path], capture_output=True, text=True, timeout=5)
  dev = res.stdout.strip()
  if not dev.startswith('/dev/'):
   return False
  # Check transport & removable flag on the parent disk as well as the partition
  info = subprocess.run(['lsblk', '-n', '-o', 'TRAN,RM', '-s', dev], capture_output=True, text=True, timeout=5)
  lines = [line.strip().lower() for line in info.stdout.splitlines() if line.strip()]
  for line in lines:
   parts = line.split()
   if 'usb' in parts or 'mmc' in parts:
    return True
   if parts and parts[-1] == '1':
    return True
  return False
 except Exception:
  return path.startswith(('/media/', '/run/media/'))


def safeEjectMount(mountPath, logCb=None):
 """Safely unmount a removable USB/SD card path before unplugging USB."""
 log = logCb or (lambda msg: None)
 if not mountPath or not os.path.exists(mountPath):
  raise Exception('Mount path not found: %s' % mountPath)

 if sys.platform.startswith('linux'):
  if not isRemovableMount(mountPath):
   raise Exception('%s is on a local/non-removable drive. Click Detect to select your camera SD card before ejecting.' % mountPath)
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


def getCacheDir(destDir):
 return os.path.join(destDir, '.pmca_cache')


def getCacheStats(destDir):
 """Return (fileCount, totalBytes) currently stored in destDir/.pmca_cache."""
 cacheDir = getCacheDir(destDir)
 if not destDir or not os.path.isdir(cacheDir):
  return 0, 0
 count = 0
 total = 0
 for fn in os.listdir(cacheDir):
  full = os.path.join(cacheDir, fn)
  if os.path.isfile(full) and not fn.endswith('.part') and fn != 'concat.txt':
   try:
    total += os.path.getsize(full)
    count += 1
   except OSError:
    pass
 return count, total


def clearCache(destDir):
 """Remove all cached local staging files from destDir/.pmca_cache."""
 cacheDir = getCacheDir(destDir)
 if destDir and os.path.isdir(cacheDir):
  shutil.rmtree(cacheDir, ignore_errors=True)


def isCacheDir(destDir, path):
 if not destDir or not path:
  return False
 try:
  return os.path.realpath(path) == os.path.realpath(getCacheDir(destDir))
 except OSError:
  return False


def deleteCachedItems(destDir, items):
 """Delete only the specified items if (and only if) they reside inside destDir/.pmca_cache."""
 deleted = 0
 for item in items:
  if _isInsideCache(destDir, item) and os.path.isfile(item.path):
   try:
    os.remove(item.path)
    deleted += 1
   except OSError:
    pass
 cacheDir = getCacheDir(destDir)
 try:
  if os.path.isdir(cacheDir) and not os.listdir(cacheDir):
   os.rmdir(cacheDir)
 except OSError:
  pass
 return deleted


def _cachedVideoPath(destDir, item):
 stem, ext = os.path.splitext(item.name)
 safeStem = ''.join(c if c.isalnum() or c in '._-' else '_' for c in stem)
 return os.path.join(getCacheDir(destDir), '%s_%d_%d%s' % (safeStem, item.size, int(item.mtime), ext))


def _isInsideCache(destDir, item):
 try:
  return os.path.realpath(os.path.dirname(item.path)) == os.path.realpath(getCacheDir(destDir))
 except OSError:
  return False


def _isCached(destDir, item):
 if _isInsideCache(destDir, item):
  return os.path.isfile(item.path)
 path = _cachedVideoPath(destDir, item)
 try:
  return os.path.isfile(path) and os.path.getsize(path) == item.size
 except OSError:
  return False


def _stageVideoLocally(item, destDir, baseBytes, totalCopyBytes, label, logCb, statusCb):
 """Return (localPath, wasCreated, bytesCopied). Reuses verified local cache if already copied."""
 cacheDir = getCacheDir(destDir)
 os.makedirs(cacheDir, exist_ok=True)
 if _isInsideCache(destDir, item) and os.path.isfile(item.path):
  logCb('Using cached local file %s (%s)' % (item.name, formatSize(item.size)))
  return item.path, False, 0
 cachedPath = _cachedVideoPath(destDir, item)
 if _isCached(destDir, item):
  logCb('Reusing cached local copy of %s (%s — skipped USB copy)' % (item.name, formatSize(item.size)))
  return cachedPath, False, 0
 partPath = cachedPath + '.part'
 try:
  logCb('%s (%s) to local staging...' % (label, formatSize(item.size)))
  copied = _copyFileWithProgress(item.path, partPath, baseBytes, totalCopyBytes, label, statusCb=statusCb)
  os.replace(partPath, cachedPath)
  return cachedPath, True, copied
 except Exception:
  try:
   if os.path.exists(partPath):
    os.remove(partPath)
  except OSError:
   pass
  raise


def importMedia(items, destDir, mergeVideos=False, remuxMts=True, audioDenoise=False, videoDenoise=False, keepCache=False, progressCb=None, statusCb=None):
 """Import selected media items into destDir, staging videos locally (with optional reusable cache) before merge/remux/denoise."""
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

 # Count only bytes that actually need copying (exclude already-cached videos)
 uncachedVideoBytes = 0
 for v in videos:
  ext = os.path.splitext(v.name)[1].lower()
  willStage = (mergeVideos and len(videos) >= 2) or (ffmpeg and ((remuxMts and ext in ('.mts', '.m2ts')) or audioDenoise or videoDenoise))
  if willStage and _isCached(destDir, v):
   continue
  uncachedVideoBytes += v.size
 totalCopyBytes = uncachedVideoBytes + sum(it.size for it in photos)
 doneBytes = 0
 outputs = []
 createdCachePaths = []
 nrTag = '_denoised' if (audioDenoise or videoDenoise) else ''
 nrDesc = []
 if audioDenoise:
  nrDesc.append('audio NR')
 if videoDenoise:
  nrDesc.append('video NR')
 nrNote = (' with ' + ' + '.join(nrDesc)) if nrDesc else ''

 report(0.0, 'Starting import...')

 try:
  if videos and mergeVideos and len(videos) >= 2:
   if not ffmpeg:
    raise Exception('ffmpeg is required to merge videos, but was not found in PATH.')
   stamp = datetime.fromtimestamp(videos[0].mtime).strftime('%Y%m%d_%H%M%S')
   outPath = _uniquePath(destDir, 'Sony_%s_merged%s.mp4' % (stamp, nrTag))
   stagedPaths = []
   for idx, v in enumerate(videos, 1):
    label = 'Copying %s (%d/%d)' % (v.name, idx, len(videos))
    staged, created, copied = _stageVideoLocally(v, destDir, doneBytes, totalCopyBytes, label, log, report)
    doneBytes += copied
    if created:
     createdCachePaths.append(staged)
    stagedPaths.append(staged)

   listPath = os.path.join(getCacheDir(destDir), 'concat.txt')
   with open(listPath, 'w', encoding='utf-8') as tf:
    for sp in stagedPaths:
     tf.write("file '%s'\n" % _concatEscape(os.path.abspath(sp)))
   try:
    totalDur = sum(_probeDuration(sp) for sp in stagedPaths) if (videoDenoise or audioDenoise) else 0.0
    procLabel = 'Merging %d clips%s' % (len(stagedPaths), nrNote)
    log('%s into %s...' % (procLabel, outPath))
    report(0.0 if videoDenoise else 99.0, procLabel + '...')
    _runFfmpegPipeline(
     ffmpeg,
     ['-f', 'concat', '-safe', '0', '-i', listPath],
     outPath,
     audioDenoise=audioDenoise,
     videoDenoise=videoDenoise,
     totalDuration=totalDur,
     label=procLabel,
     statusCb=report if (videoDenoise or audioDenoise) else None,
    )
   finally:
    try:
     os.remove(listPath)
    except OSError:
     pass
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
    needsFfmpeg = ((remuxMts and ext in ('.mts', '.m2ts')) or audioDenoise or videoDenoise)
    if needsFfmpeg and ffmpeg:
     outPath = _uniquePath(destDir, 'Sony_%s_%s%s.mp4' % (stamp, stem, nrTag))
     staged, created, copied = _stageVideoLocally(v, destDir, doneBytes, totalCopyBytes, label, log, report)
     doneBytes += copied
     if created:
      createdCachePaths.append(staged)
     totalDur = _probeDuration(staged) if (videoDenoise or audioDenoise) else 0.0
     procLabel = ('Processing %s%s' % (v.name, nrNote)) if nrNote else ('Remuxing %s to .mp4' % v.name)
     log('%s -> %s...' % (procLabel, os.path.basename(outPath)))
     report(0.0 if videoDenoise else min(99.0, doneBytes * 100.0 / max(totalCopyBytes, 1)), procLabel + '...')
     _runFfmpegPipeline(
      ffmpeg,
      ['-i', staged],
      outPath,
      audioDenoise=audioDenoise,
      videoDenoise=videoDenoise,
      totalDuration=totalDur,
      label=procLabel,
      statusCb=report if (videoDenoise or audioDenoise) else None,
     )
     try:
      os.utime(outPath, (v.mtime, v.mtime))
     except OSError:
      pass
    else:
     if needsFfmpeg and not ffmpeg:
      log('Warning: ffmpeg not found; copying %s without remux/denoise.' % v.name)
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
 finally:
  if not keepCache:
   for p in createdCachePaths:
    try:
     if os.path.isfile(p):
      os.remove(p)
    except OSError:
     pass
   cacheDir = getCacheDir(destDir)
   try:
    if os.path.isdir(cacheDir) and not os.listdir(cacheDir):
     os.rmdir(cacheDir)
   except OSError:
    pass

 report(100.0, 'Done (%d file%s imported)' % (len(outputs), '' if len(outputs) == 1 else 's'))
 log('Import complete (%d output file%s in %s)' % (len(outputs), '' if len(outputs) == 1 else 's', destDir))
 return outputs
