from __future__ import annotations

import unittest

from fastapi import HTTPException

from backend.app.services.rate_limit import check_rate


class RateLimitTests(unittest.TestCase):
    def test_local_limiter_rejects_requests_over_limit(self) -> None:
        key = "unit-test-" + self.id()
        check_rate(key, limit=1, window_s=60)
        with self.assertRaises(HTTPException) as ctx:
            check_rate(key, limit=1, window_s=60)
        self.assertEqual(ctx.exception.status_code, 429)


if __name__ == "__main__":
    unittest.main()
