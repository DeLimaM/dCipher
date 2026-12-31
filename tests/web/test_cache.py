"""The memory of the responses already computed."""

from dcipher.web.http.cache import ResponseCache
from dcipher.web.http.messages import Response


def test_the_memory_is_bounded_in_bytes():
    cache = ResponseCache(max_bytes=300)
    computed = []

    def body(name):
        computed.append(name)
        return Response(name.encode() * 50)  # 50 to 100 bytes: below the compression threshold

    cache.fetch(("a",), lambda: body("a"))
    cache.fetch(("b",), lambda: body("b"))
    cache.fetch(("a",), lambda: body("a"))  # already there: becomes the most recent
    assert computed == ["a", "b"] and cache.size == 100
    cache.fetch(("gros",), lambda: Response(b"x" * 280))
    assert cache.size <= 300
    cache.fetch(("a",), lambda: body("a"))
    assert computed == ["a", "b", "a"]  # removed for lack of room


def test_a_response_too_large_is_served_all_the_same():
    cache = ResponseCache(max_bytes=10)
    assert cache.fetch(("x",), lambda: Response(b"y" * 50)).body == b"y" * 50
    assert cache.size == 0


def test_a_concurrent_computation_does_not_spoil_the_size():
    cache = ResponseCache()
    cache.fetch(("a",), lambda: cache.fetch(("a",), lambda: Response(b"x" * 10)))
    assert cache.size == 10


def test_only_the_compressed_form_stays_in_memory():
    cache = ResponseCache()
    kept = cache.fetch(("a",), lambda: Response.hashed(b"x" * 5000, "text/plain", 6))
    assert kept.body == b"" and cache.size == len(kept.gz) < 5000


def test_a_large_file_is_compressed_once():
    load = Response.hashed(b"a" * 5000, "text/plain", 6)
    assert load.gz is not None and len(load.gz) < 5000
    assert load.size() == 5000 + len(load.gz)
    assert Response.hashed(b"a" * 5000, "text/plain", None).gz is None
    assert Response.hashed(b"a" * 10, "text/plain", 6).gz is None
    assert (
        Response.hashed(b"a", "x", 6).etag
        == Response.hashed(b"a", "x", None).etag
        != Response.hashed(b"b", "x", 6).etag
    )
