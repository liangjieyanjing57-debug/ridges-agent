"""Prepare the public ridges-bench test-generation samples for local runs (not part of the agent).

usage: python setup_samples.py <ridges-bench>/test-generation <workdir>
For each sample: clone the repository at the pinned commit into <workdir>/<sample>/app and
install the pinned pip packages listed in the sample's Dockerfile.
"""
import os
import re
import subprocess
import sys


def main(bench, work):
    pkgs = set()
    for d in sorted(os.listdir(bench)):
        df = os.path.join(bench, d, "environment", "Dockerfile")
        if not os.path.isfile(df):
            continue
        text = open(df).read().replace("\\\n", " ")
        url = re.search(r"git clone (https://github\.com/\S+?\.git)", text).group(1)
        sha = re.search(r"checkout ([0-9a-f]{40})", text).group(1)
        for line in text.splitlines():
            if "pip install" in line:
                pkgs.update(t for t in line.split() if "==" in t)
        app = os.path.join(work, d, "app")
        if not os.path.isdir(app):
            subprocess.run(["git", "clone", "-q", url, app], check=True)
            subprocess.run(["git", "-C", app, "checkout", "-q", sha], check=True)
        os.makedirs(os.path.join(app, "regression_tests"), exist_ok=True)
        print("ready", d)
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", *sorted(pkgs)], check=True)
    print("installed", sorted(pkgs))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
