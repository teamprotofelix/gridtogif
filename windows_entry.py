"""Windowed executable entry point. The packaged check runs in a fresh process."""
import sys


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--check-package':
        import traceback
        from pathlib import Path

        try:
            from check_package import run
            run(int(sys.argv[2]))
        except Exception:
            with Path('check-error.txt').open('x', encoding='utf-8') as log:
                traceback.print_exc(file=log)
            sys.exit(1)
    else:
        from app import main
        main()
