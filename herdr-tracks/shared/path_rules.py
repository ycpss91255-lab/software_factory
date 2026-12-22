import re

TEST_RX = re.compile(r"(?:^|/)(?:tests?/|test_[^/]*$|[^/]*_test\.[a-z]+$)")
