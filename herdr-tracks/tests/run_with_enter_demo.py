import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _paths  # noqa: F401
import enter_demo  # noqa: E402
import init  # noqa: E402
import init_items  # noqa: E402

init_items.PROVIDERS.append(enter_demo.demo_provider)

sys.exit(init.main())
