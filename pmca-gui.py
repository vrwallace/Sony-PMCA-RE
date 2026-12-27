#!/usr/bin/env python3
"""A simple gui interface"""
import base64
import os
import sys
import traceback
import webbrowser

import config
from pmca.commands.usb import *
from pmca import media as pmca_media
from pmca.platform.backend.senser import *
from pmca.platform.backend.usb import *
from pmca.platform.tweaks import *
from pmca.ui import *
from pmca.util import deps as pmca_deps

if getattr(sys, 'frozen', False):
 from frozenversion import version
else:
 version = None

class PrintRedirector(object):
 """Redirect writes to a function"""
 def __init__(self, func, parent=None):
  self.func = func
  self.parent = parent
 def write(self, str):
  if self.parent:
   self.parent.write(str)
  self.func(str)
 def flush(self):
  if self.parent:
   self.parent.flush()


class AppLoadTask(BackgroundTask):
 def doBefore(self):
  self.ui.setAppList([])
  self.ui.appLoadButton.config(state=DISABLED)

 def do(self, arg):
  try:
   print('')
   return list(listApps().values())
  except Exception as e:
   print('Could not load app list (%s). Click Refresh when online.' % e)

 def doAfter(self, result):
  if result:
   self.ui.setAppList(result)
  self.ui.appLoadButton.config(state=NORMAL)


class UsbBackgroundTask(BackgroundTask):
 """Base class for tasks that access the camera over USB (prevents concurrent USB claims)"""
 def doBefore(self):
  root = self.ui.master
  if hasattr(root, 'setUsbBusy'):
   root.setUsbBusy(True)

 def doAfter(self, result):
  root = self.ui.master
  if hasattr(root, 'setUsbBusy'):
   root.setUsbBusy(False)


class InfoTask(UsbBackgroundTask):
 """Task to run infoCommand()"""
 def doBefore(self):
  super(InfoTask, self).doBefore()

 def do(self, arg):
  try:
   print('')
   return infoCommand()
  except Exception:
   traceback.print_exc()

 def doAfter(self, result):
  super(InfoTask, self).doAfter(result)
  if result and hasattr(self.ui.master, 'onModelDetected'):
   self.ui.master.onModelDetected(result)


class InstallTask(UsbBackgroundTask):
 """Task to run installCommand()"""
 def doBefore(self):
  super(InstallTask, self).doBefore()
  return self.ui.getMode(), self.ui.getSelectedApk(), self.ui.getSelectedApp()

 def do(self, args):
  (mode, apkFilename, app) = args
  try:
   print('')
   if mode == self.ui.MODE_APP and app:
    installCommand(appPackage=app.package)
   elif mode == self.ui.MODE_APK and apkFilename:
    with open(apkFilename, 'rb') as f:
     installCommand(apkFile=f)
   else:
    installCommand()
  except Exception:
   traceback.print_exc()

 def doAfter(self, result):
  super(InstallTask, self).doAfter(result)


class FirmwareUpdateTask(UsbBackgroundTask):
 """Task to run firmwareUpdateCommand()"""
 def doBefore(self):
  super(FirmwareUpdateTask, self).doBefore()
  return self.ui.getSelectedDat(), self.ui.isLensUpdate()

 def do(self, args):
  datFile, lens = args
  try:
   if datFile:
    print('')
    with open(datFile, 'rb') as f:
     firmwareUpdateCommand(f, lens=lens)
  except Exception:
   traceback.print_exc()

 def doAfter(self, result):
  super(FirmwareUpdateTask, self).doAfter(result)


class StartPlatformShellTask(UsbBackgroundTask):
 def doBefore(self):
  super(StartPlatformShellTask, self).doBefore()

 def do(self, arg):
  try:
   print('')
   self.start()
  except Exception:
   traceback.print_exc()

 def start(self):
  pass

 def launchShell(self, backend):
  backend.start()
  try:
   tweaks = TweakInterface(backend)

   if next(tweaks.getTweaks(), None):
    endFlag = threading.Event()
    root = self.ui.master
    root.run(lambda: root.after(0, lambda: TweakDialog(root, tweaks, endFlag)))
    endFlag.wait()
   else:
    print('No tweaks available')
  finally:
   backend.stop()

 def doAfter(self, result):
  super(StartPlatformShellTask, self).doAfter(result)


class StartUpdaterShellTask(StartPlatformShellTask):
 """Task to run updaterShellCommand() and open TweakDialog"""
 def doBefore(self):
  super(StartUpdaterShellTask, self).doBefore()
  return self.ui.getSelectedModel()

 def do(self, model):
  try:
   print('')
   updaterShellCommand(model=model, complete=lambda dev: self.launchShell(UsbPlatformBackend(dev)))
  except Exception:
   traceback.print_exc()

 def doAfter(self, result):
  super(StartUpdaterShellTask, self).doAfter(result)
  detected = getLastDetectedModel()
  if detected and hasattr(self.ui.master, 'onModelDetected'):
   self.ui.master.onModelDetected(detected)


class StartSenserShellTask(StartPlatformShellTask):
 """Task to run senserShellCommand() and open TweakDialog"""
 def start(self):
  senserShellCommand(complete=lambda dev: self.launchShell(SenserPlatformBackend(dev)))


class DumpBackupTask(StartPlatformShellTask):
 """Task to read Backup.bin via service mode and save it to disk"""
 def doBefore(self):
  outFile = asksaveasfilename(
   title='Save Backup.bin',
   initialfile='Backup.bin',
   defaultextension='.bin',
   filetypes=[('Backup files', '.bin'), ('All files', '.*')],
  )
  if not outFile:
   return None
  super(DumpBackupTask, self).doBefore()
  return outFile

 def do(self, outFile):
  if not outFile:
   return
  try:
   print('')
   def saveBackup(dev):
    backend = SenserPlatformBackend(dev)
    backend.start()
    try:
     print('Reading Backup.bin...')
     data = backend.getBackupData()
     with open(outFile, 'wb') as f:
      f.write(data)
     print('Saved Backup.bin (%d bytes) to %s' % (len(data), outFile))
    finally:
     backend.stop()
   senserShellCommand(complete=saveBackup)
  except Exception:
   traceback.print_exc()


class ExitModeTask(StartPlatformShellTask):
 """Task to run exitModeCommand()"""
 def doBefore(self):
  super(ExitModeTask, self).doBefore()
  return self.ui.getSelectedModel()

 def do(self, model):
  try:
   print('')
   exitModeCommand(model=model)
  except Exception:
   traceback.print_exc()


class TweakApplyTask(BackgroundTask):
 """Task to run TweakInterface.apply()"""
 def doBefore(self):
  self.ui.setState(DISABLED)

 def do(self, arg):
  try:
   print('Applying tweaks...')
   self.ui.tweakInterface.apply()
  except Exception:
   traceback.print_exc()

 def doAfter(self, result):
  self.ui.setState(NORMAL)
  self.ui.cancel()


class MediaDetectTask(BackgroundTask):
 """Task to detect (and on Linux auto-reattach/mount) a connected Sony camera SD card"""
 def __init__(self, ui, quiet=False):
  super(MediaDetectTask, self).__init__(ui)
  self.quiet = quiet

 def doBefore(self):
  self.ui.setControlsState(DISABLED)
  if not self.quiet:
   self.ui.setProgress(0.0, 'Detecting Sony SD card...')

 def do(self, arg):
  try:
   mounts = pmca_media.ensureSonyCardMounted(
    timeout=4.0 if self.quiet else 8.0,
    logCb=None if self.quiet else print,
   )
   if not mounts:
    return None, []
   srcDir = mounts[0]
   items = pmca_media.scanMedia(srcDir)
   return srcDir, items
  except Exception as e:
   if not self.quiet:
    print('\nError detecting Sony SD card: %s' % e)
   return None, []

 def doAfter(self, result):
  srcDir, items = result
  if srcDir:
   self.ui.setSourceDir(srcDir)
   self.ui.setMediaItems(items)
   self.ui.setProgress(0.0, 'Ready')
  elif not self.quiet:
   print('\nNo mounted Sony SD card found. Connect the camera in Mass Storage mode or click Browse...')
   self.ui.setProgress(0.0, 'No Sony SD card found')
  self.ui.setControlsState(NORMAL)


class MediaScanTask(BackgroundTask):
 """Task to scan a mounted Sony SD card or folder for videos and photos"""
 def doBefore(self):
  self.ui.setControlsState(DISABLED)
  return self.ui.getSourceDir()

 def do(self, srcDir):
  try:
   if not srcDir:
    mounts = pmca_media.ensureSonyCardMounted(timeout=8.0, logCb=print)
    if mounts:
     srcDir = mounts[0]
    else:
     return srcDir, [], 'No mounted Sony SD card found. Connect the camera in Mass Storage mode or click Browse...'
   elif not os.path.isdir(srcDir):
    if srcDir.startswith(('/media/', '/run/media/', '/mnt/')):
     mounts = pmca_media.ensureSonyCardMounted(timeout=8.0, logCb=print)
     if mounts:
      srcDir = mounts[0]
    if not os.path.isdir(srcDir):
     return srcDir, [], 'Source folder is not available: %s. Reconnect the camera in Mass Storage mode and click Detect.' % srcDir
   items = pmca_media.scanMedia(srcDir)
   return srcDir, items, None
  except Exception as e:
   print('\nError scanning %s: %s' % (srcDir or 'source', e))
   return srcDir, [], 'Scan failed'

 def doAfter(self, result):
  srcDir, items, errMsg = result
  if srcDir:
   self.ui.setSourceDir(srcDir)
  self.ui.setMediaItems(items)
  if errMsg:
   print('\n%s' % errMsg)
   self.ui.setProgress(0.0, 'Source folder not found')
  else:
   self.ui.setProgress(0.0, 'Ready')
  self.ui.setControlsState(NORMAL)


class MediaThumbnailTask(BackgroundTask):
 """Task to extract a PNG thumbnail for a selected video or photo via ffmpeg"""
 def __init__(self, ui, item):
  super(MediaThumbnailTask, self).__init__(ui)
  self.item = item

 def do(self, arg):
  try:
   return pmca_media.generateThumbnailPng(self.item.path, maxWidth=210, maxHeight=145)
  except Exception:
   return None

 def doAfter(self, pngData):
  self.ui.onThumbnailReady(self.item, pngData)


class MediaImportTask(BackgroundTask):
 """Task to import (and optionally merge/remux/denoise) selected media files"""
 def doBefore(self):
  items = self.ui.getCheckedItems()
  destDir = self.ui.getDestDir()
  mergeVideos = self.ui.mergeVar.get()
  remuxMts = self.ui.remuxVar.get()
  audioDenoise = self.ui.audioDenoiseVar.get()
  videoDenoise = self.ui.videoDenoiseVar.get()
  keepCache = self.ui.keepCacheVar.get()
  openAfter = self.ui.openAfterVar.get()
  if not items:
   print('\nNo media files checked for import.')
   return None
  if not destDir:
   print('\nPlease select an import destination folder.')
   return None
  pmca_media.saveSettings({'import_dest': destDir})
  root = self.ui.master
  if hasattr(root, 'setUsbBusy'):
   root.setUsbBusy(True)
  self.ui.setControlsState(DISABLED)
  self.ui.setProgress(0.0, 'Starting import...')
  return items, destDir, mergeVideos, remuxMts, audioDenoise, videoDenoise, keepCache, openAfter

 def do(self, args):
  if not args:
   return None
  items, destDir, mergeVideos, remuxMts, audioDenoise, videoDenoise, keepCache, openAfter = args
  try:
   print('')
   def onStatus(pct, text):
    self.ui.run(lambda p=pct, t=text: self.ui.setProgress(p, t))
   outputs = pmca_media.importMedia(
    items,
    destDir,
    mergeVideos=mergeVideos,
    remuxMts=remuxMts,
    audioDenoise=audioDenoise,
    videoDenoise=videoDenoise,
    keepCache=keepCache,
    progressCb=print,
    statusCb=onStatus,
   )
   return destDir, outputs, openAfter
  except pmca_media.MediaImportError as e:
   print('Error: %s' % e)
   self.ui.run(lambda s=e.shortStatus: self.ui.setProgress(0.0, s))
   return None
  except OSError as e:
   print('Error: %s' % e)
   self.ui.run(lambda: self.ui.setProgress(0.0, 'File/USB I/O error'))
   return None
  except Exception:
   traceback.print_exc()
   self.ui.run(lambda: self.ui.setProgress(0.0, 'Import failed (see log)'))
   return None

 def doAfter(self, result):
  root = self.ui.master
  if hasattr(root, 'setUsbBusy'):
   root.setUsbBusy(False)
  self.ui.setControlsState(NORMAL)
  self.ui.updateCacheButton()
  if result:
   destDir, outputs, openAfter = result
   if openAfter and outputs:
    try:
     pmca_media.openFolder(destDir)
    except Exception as e:
     print('Could not open folder: %s' % e)


class MediaEjectTask(BackgroundTask):
 """Task to safely unmount the mounted Sony SD card"""
 def doBefore(self):
  srcDir = self.ui.getSourceDir()
  if not srcDir:
   print('\nNo source folder selected to eject.')
   return None
  self.ui.setControlsState(DISABLED)
  return srcDir

 def do(self, srcDir):
  if not srcDir:
   return False
  try:
   print('')
   pmca_media.safeEjectMount(srcDir, logCb=print)
   return True
  except Exception as e:
   print('Safe eject failed: %s' % e)
   return False

 def doAfter(self, ok):
  if ok:
   self.ui.setMediaItems([])
   self.ui.setProgress(0.0, 'Safely ejected — OK to unplug USB')
  self.ui.setControlsState(NORMAL)


class MainUi(UiRoot):
 """Main window"""
 def __init__(self, title):
  UiRoot.__init__(self)

  self.title(title)
  self.geometry('820x740')
  self.minsize(760, 680)
  menubar = Menu(self)
  self['menu'] = menubar

  tabs = Notebook(self, padding=5)
  tabs.pack(fill=X)

  self.infoFrame = InfoFrame(self, padding=10)
  self.installerFrame = InstallerFrame(self, padding=10)
  self.tweaksFrame = UpdaterShellFrame(self, padding=10)
  self.firmwareFrame = FirmwareFrame(self, padding=10)
  self.mediaFrame = MediaImportFrame(self, padding=10)

  self.cameraMenu = Menu(menubar, tearoff=0)
  self.cameraMenu.add_command(label='Get camera info', command=InfoTask(self.infoFrame).run)
  self.cameraMenu.add_command(label='Exit updater / service mode', command=ExitModeTask(self.tweaksFrame).run)
  self.cameraMenu.add_separator()
  self.cameraMenu.add_command(label='Check / Install dependencies...', command=lambda: DependenciesDialog(self))
  self.cameraMenu.add_separator()
  self.cameraMenu.add_command(label='Quit', command=self.destroy)
  menubar.add_cascade(label='Camera', menu=self.cameraMenu)

  tabs.add(self.infoFrame, text='Camera info')
  tabs.add(self.installerFrame, text='Install app')
  tabs.add(self.tweaksFrame, text='Tweaks')
  tabs.add(self.firmwareFrame, text='Update firmware')
  tabs.add(self.mediaFrame, text='Import media')

  docsLink = Label(self, text='Camera compatibility', foreground='blue', cursor='hand2')
  docsLink.bind('<Button-1>', lambda e: webbrowser.open_new(config.docsUrl + '/devices.html'))
  docsLink.pack(pady=(0, 5))

  self.logText = ScrollingText(self)
  self.logText.text.configure(state=DISABLED)
  self.logText.pack(fill=BOTH, expand=True)

  logControls = Frame(self, padding=(5, 4))
  logControls.pack(fill=X)
  copyBtn = Button(logControls, text='Copy log', command=self.copyLog)
  copyBtn.pack(side=LEFT)
  ToolTip(copyBtn, 'Copy all output from the log panel to your clipboard.')
  saveBtn = Button(logControls, text='Save log...', command=self.saveLog)
  saveBtn.pack(side=LEFT, padx=(5, 0))
  ToolTip(saveBtn, 'Save the log panel output to a text file.')
  clearBtn = Button(logControls, text='Clear log', command=self.clearLog)
  clearBtn.pack(side=RIGHT)
  ToolTip(clearBtn, 'Clear all text from the log panel.')

  self.redirectStreams()

 def log(self, msg):
  self.logText.text.configure(state=NORMAL)
  self.logText.text.insert(END, msg)
  self.logText.text.configure(state=DISABLED)
  self.logText.text.see(END)

 def copyLog(self):
  content = self.logText.text.get('1.0', END)
  self.clipboard_clear()
  self.clipboard_append(content)

 def saveLog(self):
  fn = asksaveasfilename(
   title='Save log',
   initialfile='pmca-log.txt',
   defaultextension='.txt',
   filetypes=[('Text files', '.txt'), ('All files', '.*')],
  )
  if fn:
   with open(fn, 'w', encoding='utf-8') as f:
    f.write(self.logText.text.get('1.0', END))

 def clearLog(self):
  self.logText.text.configure(state=NORMAL)
  self.logText.text.delete('1.0', END)
  self.logText.text.configure(state=DISABLED)

 def onModelDetected(self, model):
  self.tweaksFrame.setDetectedModel(model)

 def setUsbBusy(self, busy):
  state = DISABLED if busy else NORMAL
  self.infoFrame.infoButton.config(state=state)
  self.installerFrame.installButton.config(state=state)
  self.tweaksFrame.setButtonsState(state)
  self.firmwareFrame.fwUpdateButton.config(state=state)
  self.cameraMenu.entryconfig('Get camera info', state=state)
  self.cameraMenu.entryconfig('Exit updater / service mode', state=state)

 def redirectStreams(self):
  for stream in ['stdout', 'stderr']:
   setattr(sys, stream, PrintRedirector(lambda str: self.run(lambda: self.log(str)), getattr(sys, stream)))


class InfoFrame(UiFrame):
 def __init__(self, parent, **kwargs):
  UiFrame.__init__(self, parent, **kwargs)

  self.infoButton = Button(self, text='Get camera info', command=InfoTask(self).run, padding=5)
  self.infoButton.pack(fill=X)
  ToolTip(self.infoButton, 'Read model, serial number, firmware version, and lens info from the connected Sony camera. Also works if the camera is already in updater mode.')


class InstallerFrame(UiFrame):
 MODE_APP = 0
 MODE_APK = 1

 def __init__(self, parent, **kwargs):
  UiFrame.__init__(self, parent, **kwargs)

  self.modeVar = IntVar(value=self.MODE_APP)

  appFrame = Labelframe(self, padding=5)
  appFrame['labelwidget'] = Radiobutton(appFrame, text='Select an app from the app list', variable=self.modeVar, value=self.MODE_APP)
  appFrame.columnconfigure(0, weight=1)
  appFrame.pack(fill=X)

  self.appCombo = Combobox(appFrame, state='readonly')
  self.appCombo.bind('<<ComboboxSelected>>', lambda e: self.modeVar.set(self.MODE_APP))
  self.appCombo.grid(row=0, column=0, sticky=W+E)
  self.setAppList([])

  self.appLoadButton = Button(appFrame, text='Refresh', command=AppLoadTask(self).run)
  self.appLoadButton.grid(row=0, column=1)
  ToolTip(self.appLoadButton, 'Reload the list of community PlayMemories Camera Apps from GitHub.')

  appListLink = Label(appFrame, text='Source', foreground='blue', cursor='hand2')
  appListLink.bind('<Button-1>', lambda e: webbrowser.open_new('https://github.com/' + config.githubAppListUser + '/' + config.githubAppListRepo))
  appListLink.grid(columnspan=2, sticky=W)

  apkFrame = Labelframe(self, padding=5)
  apkFrame['labelwidget'] = Radiobutton(apkFrame, text='Select an apk', variable=self.modeVar, value=self.MODE_APK)
  apkFrame.columnconfigure(0, weight=1)
  apkFrame.pack(fill=X)

  self.apkFile = Entry(apkFrame)
  self.apkFile.grid(row=0, column=0, sticky=W+E)

  self.apkSelectButton = Button(apkFrame, text='Open apk...', command=self.openApk)
  self.apkSelectButton.grid(row=0, column=1)
  ToolTip(self.apkSelectButton, 'Choose a local Android .apk file to sideload onto a PlayMemories-compatible camera.')

  self.installButton = Button(self, text='Install selected app', command=InstallTask(self).run, padding=5)
  self.installButton.pack(fill=X, pady=(5, 0))
  ToolTip(self.installButton, 'Install the selected app onto a camera that supports PlayMemories Camera Apps (PMCA). Not supported on non-Wi-Fi models like NEX-3N.')

  self.run(AppLoadTask(self).run)

 def getMode(self):
  return self.modeVar.get()

 def openApk(self):
  fn = askopenfilename(filetypes=[('Apk files', '.apk'), ('All files', '.*')])
  if fn:
   self.apkFile.delete(0, END)
   self.apkFile.insert(0, fn)
   self.modeVar.set(self.MODE_APK)

 def getSelectedApk(self):
  return self.apkFile.get()

 def setAppList(self, apps):
  self.appList = apps
  self.appCombo['values'] = [''] + [app.name for app in apps]
  self.appCombo.current(0)

 def getSelectedApp(self):
  if self.appCombo.current() > 0:
   return self.appList[self.appCombo.current() - 1]


class FirmwareFrame(UiFrame):
 def __init__(self, parent, **kwargs):
  UiFrame.__init__(self, parent, **kwargs)

  datFrame = Labelframe(self, padding=5)
  datFrame['labelwidget'] = Label(datFrame, text='Firmware file')
  datFrame.pack(fill=X)

  self.datFile = Entry(datFrame)
  self.datFile.pack(side=LEFT, fill=X, expand=True)

  self.datSelectButton = Button(datFrame, text='Open...', command=self.openDat)
  self.datSelectButton.pack()
  ToolTip(self.datSelectButton, 'Select an official Sony firmware .dat or .upd file to flash.')

  self.lensVar = BooleanVar(value=False)
  self.lensCheck = Checkbutton(self, text='Lens firmware update (in-place, no USB reboot)', variable=self.lensVar)
  self.lensCheck.pack(anchor=W, pady=(5, 0))
  ToolTip(self.lensCheck, 'Enable for E-mount lens firmware updates, which transfer over Mass Storage without waiting for a camera body reboot.')

  self.fwUpdateButton = Button(self, text='Update firmware', command=FirmwareUpdateTask(self).run, padding=5)
  self.fwUpdateButton.pack(fill=X, pady=(5, 0))
  ToolTip(self.fwUpdateButton, 'Flash the selected firmware file to the connected camera body or attached lens. Use a charged battery and remove the SD card first.')

 def openDat(self):
  fn = askopenfilename(filetypes=[('Firmware files', '.dat .upd .UPD'), ('All files', '.*')])
  if fn:
   self.datFile.delete(0, END)
   self.datFile.insert(0, fn)

 def getSelectedDat(self):
  return self.datFile.get()

 def isLensUpdate(self):
  return self.lensVar.get()


class UpdaterShellFrame(UiFrame):
 AUTO_MODEL_LABEL = 'Auto-detect'

 def __init__(self, parent, **kwargs):
  UiFrame.__init__(self, parent, **kwargs)

  modelFrame = Frame(self)
  modelFrame.columnconfigure(1, weight=1)
  modelFrame.pack(fill=X, pady=(0, 5))
  Label(modelFrame, text='Camera model: ').grid(row=0, column=0, sticky=W)
  self.modelCombo = Combobox(modelFrame, state='readonly')
  self.modelCombo['values'] = [self.AUTO_MODEL_LABEL] + sorted(dict(getFdats()).keys())
  self.modelCombo.current(0)
  self.modelCombo.grid(row=0, column=1, sticky=W+E)
  ToolTip(self.modelCombo, 'Camera model for updater mode. Leave on Auto-detect—it fills in automatically after Get camera info or probes the model in updater mode.')

  self.startUpdaterShellButton = Button(self, text='Start tweaking (updater mode)', command=StartUpdaterShellTask(self).run, padding=5)
  self.startUpdaterShellButton.pack(fill=X)
  ToolTip(self.startUpdaterShellButton, 'Boot a temporary RAM-only tweaking shell via firmware updater mode. Requires confirming "Reset camera?" on the camera screen.')

  self.startSenserShellButton = Button(self, text='Start tweaking (service mode)', command=StartSenserShellTask(self).run, padding=5)
  self.startSenserShellButton.pack(fill=X, pady=(5, 0))
  ToolTip(self.startSenserShellButton, 'Recommended on Linux. Switches directly into Sony service mode with no camera prompts to toggle languages, recording limits, and other tweaks.')

  self.dumpBackupButton = Button(self, text='Dump Backup.bin (service mode)', command=DumpBackupTask(self).run, padding=5)
  self.dumpBackupButton.pack(fill=X, pady=(5, 0))
  ToolTip(self.dumpBackupButton, 'Read-only safety backup. Saves a full copy of the camera\'s internal Backup.bin settings file to disk without changing anything.')

  self.exitModeButton = Button(self, text='Exit updater / service mode', command=ExitModeTask(self).run, padding=5)
  self.exitModeButton.pack(fill=X, pady=(5, 0))
  ToolTip(self.exitModeButton, 'Cleanly exit updater mode or service mode and return the camera to normal without removing the battery.')

 def setDetectedModel(self, model):
  values = list(self.modelCombo['values'])
  if model in values:
   self.modelCombo.set(model)

 def getSelectedModel(self):
  val = self.modelCombo.get()
  if not val or val == self.AUTO_MODEL_LABEL:
   return None
  return val

 def setButtonsState(self, state):
  self.modelCombo.config(state='readonly' if state == NORMAL else DISABLED)
  self.startUpdaterShellButton.config(state=state)
  self.startSenserShellButton.config(state=state)
  self.dumpBackupButton.config(state=state)
  self.exitModeButton.config(state=state)


class TweakDialog(UiDialog):
 def __init__(self, parent, tweakInterface, endFlag=None):
  self.tweakInterface = tweakInterface
  self.endFlag = endFlag
  UiDialog.__init__(self, parent, "Tweaks")

 def body(self, top):
  tweakFrame = Labelframe(top, padding=5)
  tweakFrame['labelwidget'] = Label(tweakFrame, text='Tweaks')
  tweakFrame.pack(fill=X)

  self.boxFrame = Frame(tweakFrame)
  self.boxFrame.pack(fill=BOTH, expand=True)

  self.saveBackupButton = Button(top, text='Save Backup.bin...', command=self.saveBackup, padding=5)
  self.saveBackupButton.pack(fill=X, pady=(5, 0))
  ToolTip(self.saveBackupButton, 'Save an unmodified copy of the camera\'s current Backup.bin settings file to disk.')

  self.applyButton = Button(top, text='Apply', command=TweakApplyTask(self).run, padding=5)
  self.applyButton.pack(fill=X, pady=(5, 0))
  ToolTip(self.applyButton, 'Save an automatic safety snapshot to backups/, then write the checked tweak changes to the camera.')

  self.updateStatus()

 def saveBackup(self):
  if not self.tweakInterface.backupPatch:
   return
  fn = asksaveasfilename(
   title='Save Backup.bin',
   initialfile='Backup.bin',
   defaultextension='.bin',
   filetypes=[('Backup files', '.bin'), ('All files', '.*')],
  )
  if fn:
   data = self.tweakInterface.backupPatch.file.getvalue()
   with open(fn, 'wb') as f:
    f.write(data)
   print('Saved Backup.bin (%d bytes) to %s' % (len(data), fn))

 def updateStatus(self):
  for child in self.boxFrame.winfo_children():
   child.destroy()
  for id, desc, status, value in self.tweakInterface.getTweaks():
   var = IntVar(value=status)
   c = Checkbutton(self.boxFrame, text=desc + '\n' + value, variable=var, command=lambda id=id, var=var: self.setTweak(id, var.get()))
   c.pack(fill=X)

 def setTweak(self, id, enabled):
  self.tweakInterface.setEnabled(id, enabled)
  self.updateStatus()

 def setState(self, state):
  for widget in self.boxFrame.winfo_children() + [self.saveBackupButton, self.applyButton]:
   widget.config(state=state)

 def cancel(self, event=None):
  UiDialog.cancel(self, event)
  if self.endFlag:
   self.endFlag.set()


class MediaImportFrame(UiFrame):
 """Import videos and photos from a mounted Sony SD card with thumbnails and optional merge"""
 def __init__(self, parent, **kwargs):
  UiFrame.__init__(self, parent, **kwargs)
  self._items = []
  self._checked = set()
  self._thumbCache = {}
  self._currentPreviewPath = None
  self._currentPhotoImage = None
  self._lastNormalSource = None

  # Source SD card / folder row
  srcFrame = Frame(self)
  srcFrame.columnconfigure(1, weight=1)
  srcFrame.pack(fill=X)
  Label(srcFrame, text='SD / Source:').grid(row=0, column=0, sticky=W, padx=(0, 5))
  self.srcEntry = Entry(srcFrame)
  self.srcEntry.grid(row=0, column=1, sticky=W+E)
  ToolTip(self.srcEntry, 'Path to your mounted Sony SD card (e.g. /media/.../disk) or any folder containing videos/photos.')

  self.detectBtn = Button(srcFrame, text='Detect', command=self.autoDetect)
  self.detectBtn.grid(row=0, column=2, padx=(4, 0))
  ToolTip(self.detectBtn, 'Automatically detect a mounted Sony camera SD card and scan for videos and photos.')

  self.srcBrowseBtn = Button(srcFrame, text='Browse...', command=self.browseSource)
  self.srcBrowseBtn.grid(row=0, column=3, padx=(4, 0))
  ToolTip(self.srcBrowseBtn, 'Choose an SD card or media folder manually.')

  self.scanBtn = Button(srcFrame, text='Scan', command=MediaScanTask(self).run)
  self.scanBtn.grid(row=0, column=4, padx=(4, 0))
  ToolTip(self.scanBtn, 'Rescan the source folder for AVCHD (.MTS), MP4, JPG, and RAW (.ARW) files.')

  self.ejectBtn = Button(srcFrame, text='Eject SD', command=MediaEjectTask(self).run)
  self.ejectBtn.grid(row=0, column=5, padx=(4, 0))
  ToolTip(self.ejectBtn, 'Safely unmount the camera SD card so you can unplug USB without risking corrupted files.')

  # Destination folder row
  destFrame = Frame(self)
  destFrame.columnconfigure(1, weight=1)
  destFrame.pack(fill=X, pady=(5, 0))
  Label(destFrame, text='Import to:').grid(row=0, column=0, sticky=W, padx=(0, 5))
  self.destEntry = Entry(destFrame)
  self.destEntry.insert(0, pmca_media.getDefaultImportDest())
  self.destEntry.grid(row=0, column=1, sticky=W+E)
  ToolTip(self.destEntry, 'Destination folder for imported files. Defaults to /mnt/Secondary/Videos (if present) or ~/Videos, and remembers your last choice.')

  self.destBrowseBtn = Button(destFrame, text='Browse...', command=self.browseDest)
  self.destBrowseBtn.grid(row=0, column=2, padx=(4, 0))
  ToolTip(self.destBrowseBtn, 'Select the folder where imported/merged videos and photos will be saved.')

  self.openDestBtn = Button(destFrame, text='Open folder', command=self.openDestFolder)
  self.openDestBtn.grid(row=0, column=3, padx=(4, 0))
  ToolTip(self.openDestBtn, 'Open the import destination folder in your file manager.')

  # Quick-select bar
  selFrame = Frame(self)
  selFrame.pack(fill=X, pady=(6, 2))
  self.selAllBtn = Button(selFrame, text='All', width=6, command=lambda: self.selectByFilter('all'))
  self.selAllBtn.pack(side=LEFT)
  ToolTip(self.selAllBtn, 'Check all listed videos and photos.')
  self.selVidBtn = Button(selFrame, text='Videos', width=7, command=lambda: self.selectByFilter('video'))
  self.selVidBtn.pack(side=LEFT, padx=(4, 0))
  ToolTip(self.selVidBtn, 'Check all videos (.MTS / .MP4) and uncheck photos.')
  self.selPhotoBtn = Button(selFrame, text='Photos', width=7, command=lambda: self.selectByFilter('photo'))
  self.selPhotoBtn.pack(side=LEFT, padx=(4, 0))
  ToolTip(self.selPhotoBtn, 'Check all photos (.JPG / .ARW) and uncheck videos.')
  self.selNoneBtn = Button(selFrame, text='None', width=6, command=lambda: self.selectByFilter('none'))
  self.selNoneBtn.pack(side=LEFT, padx=(4, 0))
  ToolTip(self.selNoneBtn, 'Uncheck all items.')

  self.summaryLabel = Label(selFrame, text='0 selected')
  self.summaryLabel.pack(side=RIGHT)

  # Split area: media list + thumbnail preview
  bodyFrame = Frame(self)
  bodyFrame.columnconfigure(0, weight=1)
  bodyFrame.pack(fill=BOTH, expand=True, pady=(2, 0))

  listFrame = Frame(bodyFrame)
  listFrame.grid(row=0, column=0, sticky=N+S+W+E)
  listFrame.columnconfigure(0, weight=1)
  listFrame.rowconfigure(0, weight=1)

  cols = ('sel', 'type', 'name', 'date', 'size')
  self.tree = Treeview(listFrame, columns=cols, show='headings', height=7, selectmode='browse')
  self.tree.heading('sel', text='Sel')
  self.tree.heading('type', text='Type')
  self.tree.heading('name', text='File')
  self.tree.heading('date', text='Date / Time')
  self.tree.heading('size', text='Size')
  self.tree.column('sel', width=36, anchor=CENTER, stretch=False)
  self.tree.column('type', width=54, anchor=CENTER, stretch=False)
  self.tree.column('name', width=115, anchor=W)
  self.tree.column('date', width=138, anchor=W, stretch=False)
  self.tree.column('size', width=70, anchor=E, stretch=False)
  self.tree.grid(row=0, column=0, sticky=N+S+W+E)

  treeScroll = Scrollbar(listFrame, orient=VERTICAL, command=self.tree.yview)
  treeScroll.grid(row=0, column=1, sticky=N+S)
  self.tree.configure(yscrollcommand=treeScroll.set)

  self.tree.bind('<Button-1>', self._onTreeClick)
  self.tree.bind('<Double-1>', self._onTreeToggle)
  self.tree.bind('<space>', self._onTreeToggle)
  self.tree.bind('<<TreeviewSelect>>', self._onTreeSelect)

  previewFrame = Labelframe(bodyFrame, text='Preview', padding=4)
  previewFrame.grid(row=0, column=1, sticky=N+S+E, padx=(8, 0))
  self.previewImageLabel = tk.Label(
   previewFrame,
   text='Select a file\nto preview',
   width=26,
   height=9,
   background='#222222',
   foreground='#cccccc',
   relief='sunken',
  )
  self.previewImageLabel.pack()
  self.previewMetaLabel = Label(previewFrame, text='', wraplength=210, justify=LEFT)
  self.previewMetaLabel.pack(fill=X, pady=(4, 0))

  # Import options & button
  optFrame = Frame(self)
  optFrame.pack(fill=X, pady=(6, 0))

  self.mergeVar = BooleanVar(value=True)
  self.mergeCheck = Checkbutton(optFrame, text='Merge selected videos into one .mp4', variable=self.mergeVar)
  self.mergeCheck.pack(side=LEFT)
  ToolTip(self.mergeCheck, 'When 2 or more videos are checked, copy them to local disk first, then merge chronologically into one lossless-video .mp4 and clean up temporary files.')

  self.remuxVar = BooleanVar(value=True)
  self.remuxCheck = Checkbutton(optFrame, text='Convert .MTS to .mp4', variable=self.remuxVar)
  self.remuxCheck.pack(side=LEFT, padx=(10, 0))
  ToolTip(self.remuxCheck, 'Copy single AVCHD .MTS clips to local disk first, then wrap into standard .mp4 without re-encoding video.')

  self.openAfterVar = BooleanVar(value=True)
  self.openAfterCheck = Checkbutton(optFrame, text='Open folder when done', variable=self.openAfterVar)
  self.openAfterCheck.pack(side=RIGHT)
  ToolTip(self.openAfterCheck, 'Automatically open the destination folder in your file manager when import finishes.')

  nrFrame = Frame(self)
  nrFrame.pack(fill=X, pady=(3, 0))

  self.audioDenoiseVar = BooleanVar(value=False)
  self.audioDenoiseCheck = Checkbutton(nrFrame, text='Audio noise reduction', variable=self.audioDenoiseVar)
  self.audioDenoiseCheck.pack(side=LEFT)
  ToolTip(self.audioDenoiseCheck, 'Reduce mic hiss, room hum, and low-end rumble using ffmpeg (highpass + afftdn). Fast and keeps video lossless.')

  self.videoDenoiseVar = BooleanVar(value=False)
  self.videoDenoiseCheck = Checkbutton(nrFrame, text='Video noise reduction (slower)', variable=self.videoDenoiseVar)
  self.videoDenoiseCheck.pack(side=LEFT, padx=(10, 0))
  ToolTip(self.videoDenoiseCheck, 'Smooth high-ISO video grain using ffmpeg hqdn3d. Re-encodes video (uses NVIDIA NVENC or Intel/AMD VAAPI GPU if available, otherwise CPU libx264 CRF 18).')

  cacheFrame = Frame(self)
  cacheFrame.pack(fill=X, pady=(4, 0))

  self.keepCacheVar = BooleanVar(value=True)
  self.keepCacheCheck = Checkbutton(cacheFrame, text='Keep staging cache', variable=self.keepCacheVar)
  self.keepCacheCheck.pack(side=LEFT)
  ToolTip(self.keepCacheCheck, 'Keep copied raw video files in <Import to>/.pmca_cache so re-running with different merge or noise-reduction options skips the slow USB copy.')

  self.clearCacheBtn = Button(cacheFrame, text='Clear cache', command=self.clearStagingCache)
  self.clearCacheBtn.pack(side=RIGHT)
  ToolTip(self.clearCacheBtn, 'Delete checked cached files (when viewing cache with clips checked), or clear all cached staging files from <Import to>/.pmca_cache.')

  self.loadCacheBtn = Button(cacheFrame, text='Load cache', command=self.loadStagingCache)
  self.loadCacheBtn.pack(side=RIGHT, padx=(0, 6))
  ToolTip(self.loadCacheBtn, 'Load previously cached staging videos from <Import to>/.pmca_cache so you can re-merge or re-render with noise reduction even after unplugging the camera.')

  progFrame = Frame(self)
  progFrame.columnconfigure(0, weight=1)
  progFrame.pack(fill=X, pady=(5, 0))
  self.progressBar = Progressbar(progFrame, orient=HORIZONTAL, mode='determinate', maximum=100)
  self.progressBar.grid(row=0, column=0, sticky=W+E)
  self.progressLabel = Label(progFrame, text='Ready')
  self.progressLabel.grid(row=0, column=1, sticky=E, padx=(8, 0))

  self.importBtn = Button(self, text='Import selected', command=MediaImportTask(self).run, padding=5)
  self.importBtn.pack(fill=X, pady=(5, 0))
  ToolTip(self.importBtn, 'Copy (or reuse cached local staging files) and merge/remux/denoise all checked videos and photos to the destination folder.')

  self.updateEjectButton()
  self.updateCacheButton()
  self.run(lambda: self.autoDetect(quiet=True))

 def getSourceDir(self):
  return self.srcEntry.get().strip()

 def setSourceDir(self, path):
  self.srcEntry.delete(0, END)
  self.srcEntry.insert(0, path)
  if path and not pmca_media.isCacheDir(self.getDestDir(), path):
   self._lastNormalSource = path
  self.updateEjectButton()
  self.updateCacheButton()

 def updateEjectButton(self):
  src = self.getSourceDir()
  dest = self.getDestDir()
  canEject = bool(src) and not pmca_media.isCacheDir(dest, src) and pmca_media.isRemovableMount(src)
  self.ejectBtn.configure(state=NORMAL if canEject else DISABLED)

 def getDestDir(self):
  return self.destEntry.get().strip()

 def autoDetect(self, quiet=False):
  MediaDetectTask(self, quiet=quiet).run()

 def browseSource(self):
  initial = self.getSourceDir() or '/media'
  fn = askdirectory(title='Select Sony SD Card or Media Folder', initialdir=initial if os.path.isdir(initial) else os.path.expanduser('~'))
  if fn:
   self.setSourceDir(fn)
   MediaScanTask(self).run()

 def browseDest(self):
  initial = self.getDestDir() or os.path.expanduser('~')
  fn = askdirectory(title='Select Import Destination Folder', initialdir=initial if os.path.isdir(initial) else os.path.expanduser('~'))
  if fn:
   self.destEntry.delete(0, END)
   self.destEntry.insert(0, fn)
   pmca_media.saveSettings({'import_dest': fn})
   self.updateCacheButton()

 def _getCheckedCacheItems(self):
  dest = self.getDestDir()
  if not pmca_media.isCacheDir(dest, self.getSourceDir()):
   return []
  return self.getCheckedItems()

 def updateCacheButton(self):
  dest = self.getDestDir()
  viewingCache = pmca_media.isCacheDir(dest, self.getSourceDir())
  count, totalBytes = pmca_media.getCacheStats(dest)
  checkedCached = self._getCheckedCacheItems()
  if viewingCache:
   self.loadCacheBtn.configure(text='Back to SD card', state=NORMAL)
  elif count > 0:
   self.loadCacheBtn.configure(text='Load cache', state=NORMAL)
  else:
   self.loadCacheBtn.configure(text='Load cache', state=DISABLED)

  if count > 0:
   if checkedCached:
    self.clearCacheBtn.configure(text='Delete cached (%d)' % len(checkedCached), state=NORMAL)
   else:
    self.clearCacheBtn.configure(text='Clear cache (%s)' % pmca_media.formatSize(totalBytes), state=NORMAL)
  else:
   self.clearCacheBtn.configure(text='Clear cache', state=DISABLED)

 def loadStagingCache(self):
  dest = self.getDestDir()
  if pmca_media.isCacheDir(dest, self.getSourceDir()):
   if self._lastNormalSource and os.path.isdir(self._lastNormalSource):
    self.setSourceDir(self._lastNormalSource)
    MediaScanTask(self).run()
   else:
    self.autoDetect()
   return
  cacheDir = pmca_media.getCacheDir(dest)
  if not os.path.isdir(cacheDir):
   print('\nNo cached staging files found in %s' % cacheDir)
   self.updateCacheButton()
   return
  self.setSourceDir(cacheDir)
  MediaScanTask(self).run()

 def clearStagingCache(self):
  dest = self.getDestDir()
  checkedCached = self._getCheckedCacheItems()
  if checkedCached:
   removed = pmca_media.deleteCachedItems(dest, checkedCached)
   print('\nDeleted %d cached file%s from %s' % (removed, '' if removed == 1 else 's', pmca_media.getCacheDir(dest)))
   if pmca_media.getCacheStats(dest)[0] > 0:
    MediaScanTask(self).run()
   else:
    self.setMediaItems([])
    self.updateCacheButton()
  else:
   pmca_media.clearCache(dest)
   print('\nCleared staging cache in %s' % pmca_media.getCacheDir(dest))
   if pmca_media.isCacheDir(dest, self.getSourceDir()):
    self.setMediaItems([])
   self.updateCacheButton()

 def openDestFolder(self):
  dest = self.getDestDir()
  try:
   pmca_media.openFolder(dest)
  except Exception as e:
   print('\nCould not open folder: %s' % e)

 def setProgress(self, pct, text):
  self.progressBar['value'] = max(0.0, min(100.0, pct))
  self.progressLabel.configure(text=text)

 def setMediaItems(self, items):
  self._items = items
  self._checked = set()
  self._currentPreviewPath = None
  self._currentPhotoImage = None
  for row in self.tree.get_children():
   self.tree.delete(row)
  for idx, item in enumerate(items):
   self.tree.insert(
    '', END, iid=str(idx),
    values=('[ ]', item.kind, item.name, pmca_media.formatTimestamp(item.mtime), pmca_media.formatSize(item.size)),
   )
  self.previewImageLabel.configure(image='', text='Select a file\nto preview', width=26, height=9)
  self.previewMetaLabel.configure(text='')
  self._updateSummary()

 def _toggleIndex(self, idx):
  if idx < 0 or idx >= len(self._items):
   return
  if idx in self._checked:
   self._checked.remove(idx)
  else:
   self._checked.add(idx)
  mark = '[X]' if idx in self._checked else '[ ]'
  self.tree.set(str(idx), 'sel', mark)
  self._updateSummary()

 def _onTreeClick(self, event):
  region = self.tree.identify('region', event.x, event.y)
  if region != 'cell':
   return
  col = self.tree.identify_column(event.x)
  rowId = self.tree.identify_row(event.y)
  if rowId and col == '#1':
   self._toggleIndex(int(rowId))

 def _onTreeToggle(self, event=None):
  sel = self.tree.selection()
  if sel:
   self._toggleIndex(int(sel[0]))

 def _onTreeSelect(self, event=None):
  sel = self.tree.selection()
  if not sel:
   return
  item = self._items[int(sel[0])]
  self._currentPreviewPath = item.path
  self.previewMetaLabel.configure(
   text='%s (%s)\n%s  •  %s' % (item.name, item.kind, pmca_media.formatTimestamp(item.mtime), pmca_media.formatSize(item.size))
  )
  if item.path in self._thumbCache:
   self._displayThumbnail(self._thumbCache[item.path])
  else:
   self.previewImageLabel.configure(image='', text='Loading preview...', width=26, height=9)
   MediaThumbnailTask(self, item).run()

 def onThumbnailReady(self, item, pngData):
  if pngData:
   self._thumbCache[item.path] = pngData
  if self._currentPreviewPath == item.path:
   self._displayThumbnail(pngData)

 def _displayThumbnail(self, pngData):
  if not pngData:
   self.previewImageLabel.configure(image='', text='No preview\navailable', width=26, height=9)
   self._currentPhotoImage = None
   return
  try:
   photo = tk.PhotoImage(master=self, data=base64.b64encode(pngData).decode('ascii'))
   self._currentPhotoImage = photo
   self.previewImageLabel.configure(image=photo, text='', width=210, height=145)
  except Exception:
   self.previewImageLabel.configure(image='', text='Preview error', width=26, height=9)
   self._currentPhotoImage = None

 def selectByFilter(self, mode):
  self._checked = set()
  for idx, item in enumerate(self._items):
   checked = (
    mode == 'all'
    or (mode == 'video' and item.category == 'video')
    or (mode == 'photo' and item.category == 'photo')
   )
   if checked:
    self._checked.add(idx)
   self.tree.set(str(idx), 'sel', '[X]' if checked else '[ ]')
  self._updateSummary()

 def getCheckedItems(self):
  return [self._items[i] for i in sorted(self._checked) if i < len(self._items)]

 def _updateSummary(self):
  checked = self.getCheckedItems()
  nVid = sum(1 for it in checked if it.category == 'video')
  nPhoto = sum(1 for it in checked if it.category == 'photo')
  totalSize = sum(it.size for it in checked)
  if not checked:
   self.summaryLabel.configure(text='%d found  •  0 selected' % len(self._items))
  else:
   self.summaryLabel.configure(
    text='%d video%s, %d photo%s selected (%s)' % (
     nVid, '' if nVid == 1 else 's',
     nPhoto, '' if nPhoto == 1 else 's',
     pmca_media.formatSize(totalSize),
    )
   )
  self.updateCacheButton()

 def setControlsState(self, state):
  for widget in [
   self.detectBtn, self.srcBrowseBtn, self.scanBtn,
   self.destBrowseBtn, self.openDestBtn,
   self.selAllBtn, self.selVidBtn, self.selPhotoBtn, self.selNoneBtn,
   self.mergeCheck, self.remuxCheck, self.openAfterCheck,
   self.audioDenoiseCheck, self.videoDenoiseCheck, self.keepCacheCheck, self.importBtn,
  ]:
   widget.config(state=state)
  if state == DISABLED:
   self.ejectBtn.config(state=DISABLED)
   self.loadCacheBtn.config(state=DISABLED)
   self.clearCacheBtn.config(state=DISABLED)
  else:
   self.updateEjectButton()
   self.updateCacheButton()


class DepInstallTask(BackgroundTask):
 """Background task to run a dependency installation action from DependenciesDialog"""
 def __init__(self, dialog, actionFunc):
  super(DepInstallTask, self).__init__(dialog)
  self.actionFunc = actionFunc

 def doBefore(self):
  self.ui.setBusy(True)

 def do(self, arg):
  try:
   print('')
   self.actionFunc(print)
  except Exception as e:
   print('Install failed: %s' % e)

 def doAfter(self, result):
  self.ui.setBusy(False)
  self.ui.refreshStatus()


class DependenciesDialog(UiDialog):
 """Dialog showing required/optional tools with one-click Linux install options"""
 def __init__(self, parent):
  self._repoRoot = os.path.dirname(os.path.abspath(__file__))
  self._statuses = []
  UiDialog.__init__(self, parent, 'System Tools & Dependencies')

 def body(self, top):
  self.statusFrame = Labelframe(top, text='Detected tools', padding=8)
  self.statusFrame.pack(fill=BOTH, expand=True)

  btnFrame = Frame(top, padding=(0, 8, 0, 0))
  btnFrame.pack(fill=X)

  self.installToolsBtn = Button(btnFrame, text='Install missing tools (ffmpeg / libusb)', command=self.installMissingTools, padding=4)
  self.installToolsBtn.pack(fill=X)
  ToolTip(self.installToolsBtn, 'Install missing Linux system tools (ffmpeg, libusb-1.0) using your system package manager (prompts for administrator password).')

  self.installUdevBtn = Button(btnFrame, text='Install Sony USB udev rule', command=self.installUdev, padding=4)
  self.installUdevBtn.pack(fill=X, pady=(4, 0))
  ToolTip(self.installUdevBtn, 'Install 99-sony-pmca.rules into /etc/udev/rules.d/ so Sony cameras work over USB without sudo.')

  self.installDesktopBtn = Button(btnFrame, text='Create / Update Desktop shortcut', command=self.installDesktop, padding=4)
  self.installDesktopBtn.pack(fill=X, pady=(4, 0))
  ToolTip(self.installDesktopBtn, 'Create or update the Sony PMCA-RE launcher on your Desktop.')

  bottomRow = Frame(top, padding=(0, 6, 0, 0))
  bottomRow.pack(fill=X)
  self.refreshBtn = Button(bottomRow, text='Re-check', command=self.refreshStatus)
  self.refreshBtn.pack(side=LEFT)
  self.closeBtn = Button(bottomRow, text='Close', command=self.cancel)
  self.closeBtn.pack(side=RIGHT)

  self.refreshStatus()

 def refreshStatus(self):
  for child in self.statusFrame.winfo_children():
   child.destroy()
  self._statuses = pmca_deps.checkDependencies()
  for row, dep in enumerate(self._statuses):
   badge = '[OK]' if dep.installed else '[Missing]'
   color = '#1b7f2a' if dep.installed else '#b3261e'
   tk.Label(self.statusFrame, text=badge, foreground=color, font=('TkDefaultFont', 9, 'bold')).grid(row=row, column=0, sticky=W, padx=(0, 8), pady=2)
   Label(self.statusFrame, text=dep.name).grid(row=row, column=1, sticky=W, padx=(0, 10), pady=2)
   Label(self.statusFrame, text=dep.detail).grid(row=row, column=2, sticky=W, pady=2)
  self._updateButtons()

 def _updateButtons(self):
  missingSys = [d.id for d in self._statuses if d.id in ('ffmpeg', 'libusb') and not d.installed and d.fixable]
  udevMissing = any(d.id == 'udev' and not d.installed and d.fixable for d in self._statuses)
  self.installToolsBtn.config(state=NORMAL if missingSys else DISABLED)
  self.installUdevBtn.config(state=NORMAL if udevMissing else DISABLED)
  self.installDesktopBtn.config(state=NORMAL if sys.platform.startswith('linux') else DISABLED)

 def setBusy(self, busy):
  state = DISABLED if busy else NORMAL
  for btn in [self.installToolsBtn, self.installUdevBtn, self.installDesktopBtn, self.refreshBtn, self.closeBtn]:
   btn.config(state=state)

 def installMissingTools(self):
  missingSys = [d.id for d in self._statuses if d.id in ('ffmpeg', 'libusb') and not d.installed]
  DepInstallTask(self, lambda log: pmca_deps.installSystemTools(missingSys, logCb=log)).run()

 def installUdev(self):
  DepInstallTask(self, lambda log: pmca_deps.installUdevRule(self._repoRoot, logCb=log)).run()

 def installDesktop(self):
  DepInstallTask(self, lambda log: pmca_deps.installDesktopShortcut(self._repoRoot, logCb=log)).run()


def main():
 """Gui main"""
 ui = MainUi('OpenMemories: pmca-gui' + (' ' + version if version else ''))
 ui.mainloop()


if __name__ == '__main__':
 main()
