import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _paths  # noqa: F401
import guided  # noqa: E402
import guided_demo  # noqa: E402
import init  # noqa: E402
import init_items  # noqa: E402

init_items.PROVIDERS.append(guided_demo.demo_provider)
tool = sys.argv.pop(1)
sys.exit({"init": init.main, "guided": guided.main}[tool]())
