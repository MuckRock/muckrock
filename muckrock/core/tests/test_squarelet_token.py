"""
Tests for fetching and caching the Squarelet access token under a Redis lock
"""

# Django
from django.conf import settings
from django.core.cache import caches
from django.test import SimpleTestCase

# Standard Library
import threading

# Third Party
import requests_mock

# MuckRock
from muckrock.core.utils import get_squarelet_access_token

TOKEN_KEY = "squarelet_access_token"
LOCK_KEY = "squarelt_access_token"


class TestSquareletAccessToken(SimpleTestCase):
    """The token is fetched once and shared through the lock cache"""

    def setUp(self):
        self.cache = caches["lock"]
        self.cache.delete_many([TOKEN_KEY, LOCK_KEY])
        self.addCleanup(self.cache.delete_many, [TOKEN_KEY, LOCK_KEY])
        self.token_url = f"{settings.SQUARELET_URL}/openid/token"

    def test_fetches_the_token_once_and_caches_it(self):
        """A second call uses the cached token instead of asking Squarelet again"""
        with requests_mock.Mocker() as mock:
            mock.post(self.token_url, json={"access_token": "abc", "expires_in": 60})
            assert get_squarelet_access_token() == "abc"
            assert get_squarelet_access_token() == "abc"
        assert mock.call_count == 1

    def test_lock_expires_if_its_holder_dies(self):
        """The lock is held with a TTL, so a crashed holder can't block refreshes"""
        ttls = []

        def token_response(request, context):
            # pylint: disable=unused-argument
            ttls.append(self.cache.ttl(LOCK_KEY))
            return {"access_token": "abc", "expires_in": 60}

        with requests_mock.Mocker() as mock:
            mock.post(self.token_url, json=token_response)
            get_squarelet_access_token()
        # ttl() is None when the key never expires
        assert ttls[0] is not None
        assert 0 < ttls[0] <= 30

    def test_waits_for_the_lock_and_uses_the_holders_token(self):
        """A caller blocked on the lock uses the token its holder cached"""
        held = self.cache.lock(LOCK_KEY, timeout=10)
        assert held.acquire(blocking=False)
        results = []
        with requests_mock.Mocker() as mock:
            mock.post(self.token_url, json={"access_token": "new", "expires_in": 60})
            waiter = threading.Thread(
                target=lambda: results.append(get_squarelet_access_token())
            )
            waiter.start()
            waiter.join(timeout=0.5)
            assert waiter.is_alive()

            self.cache.set(TOKEN_KEY, "from-holder", 60)
            held.release()
            waiter.join(timeout=5)
        assert results == ["from-holder"]
        assert mock.call_count == 0
