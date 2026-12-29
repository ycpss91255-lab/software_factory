from pathlib import Path
import shutil


def deploy_dependencies(ws):
    source = Path(__file__).resolve().parents[1]
    app = Path(ws) / ".herdr-tracks" / "app"
    for folder in ("shared", "use"):
        (app / folder).mkdir(parents=True)
        for module in (source / folder).glob("*.py"):
            shutil.copyfile(module, app / folder / module.name)
    shutil.copyfile(source / "policy.default.toml", app / "policy.default.toml")
