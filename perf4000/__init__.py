"""perf4000 - drive a Nikon Coolscan (LS-4000 ED) from Python.

The scanner lives on FireWire under one initiator at a time; this package is
the single owner of that device on M90q.  Everything else (CLI, the GTK
application, and the LAN API a remote client would talk to) goes through the
same functions here.
"""
__version__ = "0.4.13"
