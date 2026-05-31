import sys
import platform
import os

def verify():
    print("--- Python Environment Verification ---")
    print(f"Python Version: {sys.version}")
    print(f"Python Executable: {sys.executable}")
    print(f"Platform: {platform.platform()}")
    print(f"Default Encoding: {sys.getdefaultencoding()}")
    print("-" * 40)

    version = sys.version_info
    if version.major == 3 and version.minor == 14:
        print("SUCCESS: Python 3.14 detected.")
    else:
        print(f"WARNING: Expected Python 3.14, but found {version.major}.{version.minor}")

if __name__ == "__main__":
    verify()
