"""Names `vulture` reports as unused although something outside the code calls them (`make lint`)."""

from dcipher.domain.analysis import measure_catalog
from dcipher.domain.boardtables import live_reference
from dcipher.logger import recorder
from dcipher.web import reception

# http.server reads these class attributes and calls the do_* methods by name.
_.protocol_version
_.server_version
_.log_message
_.close_connection
_.daemon_threads
_.disable_nagle_algorithm
_.do_GET
_.do_HEAD
_.do_PUT
_.do_POST
_.do_DELETE
# socketserver calls service_actions in serve_forever; python-can calls on_message_received.
reception.IngestServer.service_actions
recorder
_.on_message_received
# Counted for whoever reads the archive's state file.
_.orphans
# Signals defined but shown only in diagnostics: checked against definitions.yaml by the tests.
measure_catalog.DIAGNOSTIC_ONLY
# Curve forms the browser draws: checked against MEASURES and plot.js by the tests.
measure_catalog.FORMS
# The board's live decoding in Python: the tests check the C core against it.
live_reference.LiveReference
_.shown
# Fields read all together, by `vars` or by name, to write the JSON of the pages.
_.short
_.ref
_.clip
_.smooth
_.warn
_.crit
_.length_s
_.counter_counts
_.idle_s
_.cut_s
_.longest_idle_s
_.trip_km_delta
_.trip_fuel_delta
_.clutch_presses
_.clutch_s
_.reverse_count
_.raw_path
_.stale_defs
# Read all together, to place an answer in the cache.
_.subject
