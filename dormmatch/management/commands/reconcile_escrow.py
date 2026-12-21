"""Old name for `monitor_escrow` (phase 5), kept so existing notes and schedules still work."""
from dormmatch.management.commands.monitor_escrow import Command as MonitorCommand


class Command(MonitorCommand):
    help = "Alias of monitor_escrow."
