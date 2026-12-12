"""The page cache web.cache does not touch the real state/web_cache.json in tests (autofixture no_real_web_cache)."""
import web.cache
from jobhunter import config

REAL = config.ROOT / "state" / "web_cache.json"


def test_web_cache_is_temporary_in_every_test():
    """A test without a patch of its own: cached() used to read the real cache, and the background refresh of
    nav_counts (stale_ok) wrote to it, so the mtime of state/web_cache.json changed after pytest."""
    before = REAL.stat().st_mtime_ns if REAL.exists() else None
    assert web.cache.WEB_CACHE_FILE != REAL
    assert web.cache._memory_cache == {}  # not read from disk, not carried over from another test

    web.cache.put("probe", [1], "value")

    assert web.cache.WEB_CACHE_FILE.exists()
    assert (REAL.stat().st_mtime_ns if REAL.exists() else None) == before
