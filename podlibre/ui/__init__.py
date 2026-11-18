"""
The window.

Everything in this package imports Qt. The model, the workflow engine, the task
registry and the plugin loader do not, and run without a display, which is why
most of Podlibre is tested in a tenth of a second.

Nothing here reads a show file: ``podlibre.__main__`` does, and hands this
package what to draw. Plugins share the process and build their own pages; the
window mounts them and sends them events.
"""
