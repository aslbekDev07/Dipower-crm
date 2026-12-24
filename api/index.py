"""Vercel entry point: serves /api/* with the same handler the local server uses."""
import logging, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server  # noqa: E402

logging.basicConfig(level=logging.INFO, format='%(levelname)s %(message)s')


class handler(server.Handler):
    def dispatch(self, method):
        # Behind Vercel's proxy the socket address is not the visitor; rate limits need the real one.
        forwarded = self.headers.get('x-real-ip') or self.headers.get('x-forwarded-for', '').split(',')[0].strip()
        if forwarded: self.client_address = (forwarded, 0)
        server.setup_hosted()
        super().dispatch(method)
