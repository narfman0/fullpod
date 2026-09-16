"""One `APIRouter` per domain, wired by `app.create_app`. Each router reads
its state through `deps.services` and its caller through `deps.identity`;
none imports `app.py`."""
