"""VM Manager IP-sniffer: Windows-service die passief meeluistert op de VMnets.

Draait als administrator (vnetsniffer vereist dat), maar doet maar één ding: per VMnet
``vnetsniffer.exe`` starten en bijhouden welk MAC welk IP gebruikt. De backend leest die
tabel via een named pipe die alleen de geïnstalleerde gebruiker mag openen. De service
neemt geen opdrachten aan en geeft geen pakketinhoud door.
"""
