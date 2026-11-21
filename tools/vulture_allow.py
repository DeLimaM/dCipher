"""Names `vulture` reports as unused although something outside the code calls them (`make lint`)."""

from dcipher.core import web
from dcipher.logger import recorder
from dcipher.server import ingest
from dcipher.viewer import measures

# http.server reads these class attributes and calls the do_* methods by name.
_.protocol_version
_.server_version
_.log_message
_.close_connection
_.daemon_threads
_.do_GET
_.do_HEAD
_.do_PUT
_.do_POST
_.do_DELETE
# socketserver calls service_actions in serve_forever; python-can calls on_message_received.
ingest.IngestServer.service_actions
recorder
_.on_message_received
web
# Signals defined but shown only in diagnostics: checked against definitions.yaml by the tests.
measures.DIAGNOSTIC_ONLY
# Curve forms the browser draws: checked against MEASURES and plot.js by the tests.
measures.FORMS
