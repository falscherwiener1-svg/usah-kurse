#!/usr/bin/env python3
"""ABGELÖST: Der kostenlose IEX-HIST-Endpunkt ist abgeschaltet (HTTP 403) –
die Tagesläufe scheitern seit 2026-11-13 im Schritt "Run python update.py".
Ersatz ist prices_close.py (Yahoo-Finance-Chart-API) mit identischer
scan()-Schnittstelle. Diese Datei bleibt nur als Import-Shim, damit alte
Aufrufer nicht brechen. Der ursprüngliche IEX-PCAP-Parser liegt in der
Git-Historie dieses Repos."""
from prices_close import scan, split_events, trading_days, HIST_API  # noqa: F401
