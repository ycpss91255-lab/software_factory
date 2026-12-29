import argparse
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gates"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))
from file_runner import check_execution, configured_command, file_command  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--worktree", required=True, type=Path)
    parser.add_argument("--file", required=True)
    args = parser.parse_args()
    code = 1
    try:
        command = configured_command()
        if not command:
            raise ValueError("缺少 test.command")
        argv = file_command(command, args.worktree, args.file)
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("GIT_") and k not in ("GH_TOKEN", "GITHUB_TOKEN")}
        result = subprocess.run(argv, cwd=args.worktree, env=env, capture_output=True, timeout=1800)
        code = result.returncode
        sys.stdout.buffer.write(result.stdout)
        sys.stderr.buffer.write(result.stderr)
        check_execution(code, (result.stdout + b"\n" + result.stderr).decode(errors="replace"))
    except subprocess.TimeoutExpired as exc:
        sys.stdout.buffer.write(exc.stdout or b"")
        sys.stderr.buffer.write(exc.stderr or b"")
        print("草稿無法執行：測試執行器逾時", file=sys.stderr)
    except (OSError, ValueError) as exc:
        print(f"草稿無法執行：{exc}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
