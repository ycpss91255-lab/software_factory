import re

TEST_RX = re.compile(r"(?:^|/)(?:tests?/|test_[^/]*$|[^/]*_test\.[a-z]+$)")


def merge_test_paths(paths, locked):
    return {p for p in paths if p in locked or TEST_RX.search(p)}
