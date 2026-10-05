"""
The window.

Everything in this package imports Qt; nothing outside it does. The model, the
workflow engine, the capability gate and the plugin host all run without a
display, which is why most of Podlibre is tested in a tenth of a second.

Nothing here runs plugin code either. A plugin is a process on the other side of
the workflow engine; what reaches this package is data describing what to draw.
"""
