"""Release the embedded Viewer before an end-to-end test updates or moves its archive."""

from contextlib import closing, contextmanager

from wab_viewer.main import create_app


@contextmanager
def archive_client(root):
    app = create_app(root)
    with closing(app.extensions["viewer"]), app.test_client() as client:
        yield client
