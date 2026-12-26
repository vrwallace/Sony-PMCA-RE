"""Gui related classes"""

import threading
from queue import Queue, Empty
import tkinter as tk
from tkinter import *
from tkinter.ttk import *
from tkinter.filedialog import askdirectory, askopenfilename, asksaveasfilename
from tkinter.simpledialog import Dialog

class UiRoot(Tk):
 def __init__(self):
  Tk.__init__(self)
  self._queue = Queue()
  self._processQueue()

 def run(self, func):
  """Post functions to run them on the main thread"""
  self._queue.put(func)

 def _processQueue(self):
  while True:
   try:
    self._queue.get(block=False)()
   except Empty:
    break
  self.after(100, self._processQueue)


class UiFrame(Frame):
 def run(self, func):
  self.master.run(func)


class UiDialog(Dialog):
 def run(self, func):
  self.master.run(func)

 def buttonbox(self):
  pass


class BackgroundTask(object):
 """Similar to Android's AsyncTask"""
 def __init__(self, ui):
  self.ui = ui

 def doBefore(self):
  """Runs on the main thread, returns arg"""
  pass
 def do(self, arg):
  """Runs on a separate thread, returns result"""
  pass
 def doAfter(self, result):
  """Runs on the main thread again"""
  pass

 def run(self):
  """Invoke this on the main thread only"""
  arg = self.doBefore()
  threading.Thread(target=self._onThread, args=[arg]).start()

 def _onThread(self, arg):
  result = self.do(arg)
  self.ui.run(lambda: self.doAfter(result))


class ScrollingText(Frame):
 """A wrapper for a Text widget with a scrollbar"""
 def __init__(self, parent):
  Frame.__init__(self, parent)
  Grid.columnconfigure(self, 0, weight=1)
  Grid.rowconfigure(self, 0, weight=1)
  self.scrollbar = Scrollbar(self)
  self.scrollbar.grid(row=0, column=1, sticky=N+S)
  self.text = Text(self, wrap=WORD, yscrollcommand=self.scrollbar.set)
  self.text.grid(row=0, column=0, sticky=N+S+W+E)
  self.scrollbar.config(command=self.text.yview)


class ToolTip(object):
 """Simple hover tooltip for Tkinter widgets"""
 def __init__(self, widget, text, delay=400):
  self.widget = widget
  self.text = text
  self.delay = delay
  self._afterId = None
  self._tipWindow = None
  widget.bind('<Enter>', self._schedule, add='+')
  widget.bind('<Leave>', self._hide, add='+')
  widget.bind('<ButtonPress>', self._hide, add='+')
  widget.bind('<Destroy>', self._hide, add='+')

 def _schedule(self, event=None):
  self._cancel()
  self._afterId = self.widget.after(self.delay, self._show)

 def _cancel(self):
  if self._afterId is not None:
   try:
    self.widget.after_cancel(self._afterId)
   except Exception:
    pass
   self._afterId = None

 def _show(self):
  self._afterId = None
  if self._tipWindow or not self.text:
   return
  try:
   if not self.widget.winfo_exists():
    return
   x = self.widget.winfo_rootx() + 16
   y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
   tw = tk.Toplevel(self.widget)
   tw.wm_overrideredirect(True)
   label = tk.Label(
    tw,
    text=self.text,
    justify=LEFT,
    background='#ffffe0',
    foreground='#111111',
    relief='solid',
    borderwidth=1,
    wraplength=280,
    padx=6,
    pady=4,
   )
   label.pack()
   tw.update_idletasks()
   sw = self.widget.winfo_screenwidth()
   sh = self.widget.winfo_screenheight()
   w = tw.winfo_reqwidth()
   h = tw.winfo_reqheight()
   if x + w > sw - 8:
    x = max(8, sw - w - 8)
   if y + h > sh - 8:
    y = max(8, self.widget.winfo_rooty() - h - 4)
   tw.wm_geometry('+%d+%d' % (x, y))
   self._tipWindow = tw
  except Exception:
   self._hide()

 def _hide(self, event=None):
  self._cancel()
  tw = self._tipWindow
  self._tipWindow = None
  if tw is not None:
   try:
    tw.destroy()
   except Exception:
    pass
