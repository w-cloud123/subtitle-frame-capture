import subprocess


def run_media_tool(command, cancelled=None):
    try:
        options = {"encoding": "utf-8", "errors": "replace", "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
        if cancelled is None:
            return subprocess.run(command, check=True, capture_output=True, **options).stdout
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options) as process:
            try:
                while True:
                    cancelled()
                    try:
                        stdout, stderr = process.communicate(timeout=0.2)
                    except subprocess.TimeoutExpired:
                        continue
                    if process.returncode:
                        raise subprocess.CalledProcessError(process.returncode, command, stdout, stderr)
                    return stdout
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
    except subprocess.CalledProcessError as error:
        raise RuntimeError(f"{subprocess.list2cmdline(command)} 退出码 {error.returncode}：{error.stderr.strip()}") from error
    except OSError as error:
        raise RuntimeError(f"无法启动 {subprocess.list2cmdline(command)}：{error}") from error
