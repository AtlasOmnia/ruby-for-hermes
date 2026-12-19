"""Exercise a temporary Ruby profile with fictional aliases; no provider requests."""
import os
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ruby.integrations import main


def demo():
    with TemporaryDirectory() as root:
        home = Path(root).resolve() / "profiles" / "ruby"
        (home / "workspace").mkdir(mode=0o700, parents=True)
        with patch.dict(os.environ, HERMES_HOME=str(home), RUBY_DATA=str(home / "workspace")):
            for args in (["gmail", "example-mail", "work"], ["todoist", "example-tasks", "personal"],
                         ["disable", "gmail"]):
                stream = StringIO()
                with redirect_stdout(stream):
                    if main(args):
                        raise RuntimeError("preview refused")
                text, code = stream.getvalue().split("Repeat the same command with --confirm ")
                print(text.strip())
                if main(args + ["--confirm", code.strip()]):
                    raise RuntimeError("save failed")
            if not main(["todoist", "replacement", "work"]):
                raise RuntimeError("unexpected replacement")
            return main([])


if __name__ == "__main__":
    raise SystemExit(demo())
