import os
from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

import x_scraper


@patch.dict(os.environ, {"X_SCRAPER_KEY": "old"}, clear=True)
@patch.object(x_scraper, "X_ACCOUNTS", {"test": [{"handle": "demo", "name": "Demo", "verify": True}]})
@patch("x_scraper.requests.get")
class SignalTests(TestCase):
    def test_opt_in_keeps_freshness_and_verification_flags(self, get):
        os.environ.update(X_SIGNAL_PROVIDER="blipbird", BLIPBIRD_API_KEY="new")
        old = datetime.now(timezone.utc) - timedelta(days=2)
        get.return_value.status_code = 200
        get.return_value.json.return_value = {"data": {"tweets": [
            {"id": "1", "text": "stale", "createdAt": old.strftime("%a %b %d %H:%M:%S %z %Y")},
            {"id": "2", "text": "fresh"},
            {"id": "3", "text": "over limit"},
        ]}}
        signals = x_scraper.collect_x_signals(max_per_account=1)
        self.assertEqual([s["text"] for s in signals], ["fresh"])
        self.assertTrue(signals[0]["verify"])
        self.assertEqual(signals[0]["url"], "https://x.com/demo/status/2")
        get.assert_called_once_with("https://api.blipbird.com/twitter/user/last_tweets",
                                    params={"userName": "demo"}, headers={"X-API-Key": "new"},
                                    timeout=10, allow_redirects=False)

    def test_no_fallback_to_legacy_secret(self, get):
        os.environ["X_SIGNAL_PROVIDER"] = "blipbird"
        self.assertEqual(x_scraper.collect_x_signals(), [])
        get.assert_not_called()

    def test_shutdown_is_non_blocking_and_does_not_switch_hosts(self, get):
        os.environ["BLIPBIRD_API_KEY"] = "unused"
        get.return_value.status_code = 410
        self.assertEqual(x_scraper.collect_x_signals(), [])
        get.assert_called_once()
        self.assertEqual(get.call_args.args[0], "https://api.twitterapi.io/twitter/user/last_tweets")
        self.assertEqual(get.call_args.kwargs["headers"]["X-API-Key"], "old")
